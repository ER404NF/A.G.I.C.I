"""Store a manually imported Borsa Istanbul daily file as bars (CLOSEOUT 04-10; M0.23, M0.28, M4.27;
ADR-0087).

Borsa Istanbul offers no free bulk history the project may scrape (M0.23), so a person saves or
exports a file and imports it. The manifest (M0.28) and the ``ohlcv_v1`` layout
(``date,open,high,low,close,volume``; the project's own documented interpretation, M0.28 gives no
columns) were validated and parked by ``data_sources/providers/manual_import``. This module
takes the next step: after the file passes EVERY check below it becomes ordinary M4 daily bars
under provider ``borsa_istanbul_import`` / feed ``manual_csv`` and the pair moves to
``accepted/``; a file that fails any check moves to ``rejected/`` with the reasons and not one bar
is stored (a manual file is one unit: it is never partly imported or coerced).

Checks: the manifest loads and is valid; its market is Borsa Istanbul (``BIST`` / ``XIST``); the
instrument exists, trades on ``XIST`` and carries the manifest's symbol; every row has a real date,
finite numbers, a consistent OHLC and non-negative volume; no date repeats; the rows' first and last
date are the ones the manifest declares; and the manifest's adjustment has an M4 equivalent.

Labels: the quality is ``MANUAL_IMPORTED`` unless the person declares, with ``official=True``, that
the file is Borsa Istanbul's own bulletin data; then it is ``OFFICIAL_DELAYED_MANUAL`` (the system
cannot verify the claim; the report records that the person made it). Bars are never labelled real
time. The daily bar spans the local calendar day of the manifest's time zone; its session is
``REGULAR``, an assumption (the file does not say which hours a day covers; the Alpaca daily bars
are stored the same way) that keeps a daily chart's default session filter from hiding it.

M4.27's bulletin command (``import-bist-bulletin``) needs the schema of a real saved bulletin, which
no one has supplied: "parse only after actual file schema is inspected/versioned". It is not built.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.data_sources.contracts import AdjustmentMode as SourceAdjustment
from trading_platform.data_sources.providers.manual_import.csv_provider import REQUIRED_COLUMNS
from trading_platform.data_sources.providers.manual_import.manifest import ImportManifest
from trading_platform.data_sources.providers.manual_import.workflow import (
    accept_import,
    reject_import,
)
from trading_platform.instruments.models import Instrument, Venue
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    MarketDataQuality,
    SessionKind,
)
from trading_platform.marketdata.ingest import IngestRequest, ingest_bars
from trading_platform.marketdata.models import NS_PER_SECOND, InvalidMarketDataError, MarketBar
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.settlement import settlement_state

PROVIDER_ID = "borsa_istanbul_import"  # the policy rule that already exists for this source
FEED_ID = "manual_csv"
DAILY_SECONDS = 86_400
BIST_MARKETS = frozenset({"BIST", "XIST"})
BIST_MIC = "XIST"
#: the manifest's adjustment words that have an M4 equivalent; the other two are refused
ADJUSTMENTS: dict[SourceAdjustment, AdjustmentMode] = {
    SourceAdjustment.RAW: AdjustmentMode.RAW,
    SourceAdjustment.SPLIT_ADJUSTED: AdjustmentMode.SPLIT_ADJUSTED,
    SourceAdjustment.DIVIDEND_ADJUSTED: AdjustmentMode.DIVIDEND_ADJUSTED,
}
#: a bad file is described by at most this many reasons (the first ones are the useful ones)
MAX_REASONS = 20
#: lowest claim first: a series holding both is labelled by the lower one
_CLAIM_ORDER = (
    MarketDataQuality.MANUAL_IMPORTED.value,
    MarketDataQuality.OFFICIAL_DELAYED_MANUAL.value,
)


class ImportRefused(Exception):
    """The file cannot be imported; ``reasons`` are plain sentences, safe to show and to store."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons = reasons


@dataclass
class ImportReport:
    accepted: bool
    data_file: str
    symbol: str | None = None
    instrument_id: str | None = None
    rows: int = 0
    first_date: str | None = None
    last_date: str | None = None
    quality: str | None = None
    series_quality: str | None = None  # what the stored series is labelled after this file
    adjustment: str | None = None
    content_sha256: str | None = None
    bars_written: int = 0
    stored_at: str | None = None  # where the accepted pair now lives
    reasons: list[str] = field(default_factory=list)


def load_manifest(path: Path) -> ImportManifest:
    """The manifest from a YAML or JSON file (JSON is YAML). Unknown fields and bad values are
    refused, each named."""

    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as exc:
        raise ImportRefused([f"the manifest cannot be read: {type(exc).__name__}"]) from exc
    if not isinstance(raw, dict):
        raise ImportRefused(["the manifest is not a mapping of fields"])
    try:
        return ImportManifest.model_validate(raw)
    except ValidationError as exc:
        raise ImportRefused(
            [f"manifest {'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]
        ) from exc


def _number(text: str | None, name: str, line: int, reasons: list[str]) -> Decimal | None:
    try:
        number = Decimal((text or "").strip())
    except InvalidOperation:
        reasons.append(f"line {line}: {name} is not a number")
        return None
    if not number.is_finite():
        reasons.append(f"line {line}: {name} is not finite")
        return None
    return number


def parse_rows(
    csv_path: Path,
    manifest: ImportManifest,
    *,
    instrument_id: uuid.UUID,
    now: datetime,
    quality: MarketDataQuality,
) -> list[MarketBar]:
    """Every row as a daily bar, or ``ImportRefused`` naming what is wrong. Nothing is coerced."""

    try:
        zone = ZoneInfo(manifest.timezone)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        # OSError: on Windows an over-long name fails to open as a path (Errno 22) rather than
        # raising ZoneInfoNotFoundError, and it is still just "not a zone name" to the importer.
        raise ImportRefused([f"the timezone {manifest.timezone!r} is not a known zone"]) from exc
    adjustment = ADJUSTMENTS.get(manifest.adjustment)
    if adjustment is None:
        raise ImportRefused(
            [
                f"adjustment {manifest.adjustment.value} has no equivalent here; declare RAW, "
                "SPLIT_ADJUSTED or DIVIDEND_ADJUSTED"
            ]
        )
    reasons: list[str] = []
    bars: dict[date, MarketBar] = {}
    now_ns = int(now.timestamp()) * NS_PER_SECOND
    try:
        handle = csv_path.open(newline="", encoding="utf-8")
    except OSError as exc:
        raise ImportRefused([f"the data file cannot be read: {type(exc).__name__}"]) from exc
    with handle:
        reader = csv.DictReader(handle)
        try:
            columns = reader.fieldnames or []
            missing = [c for c in REQUIRED_COLUMNS if c not in columns]
            if missing:
                raise ImportRefused([f"the file is missing the ohlcv_v1 columns {missing}"])
            for line, row in enumerate(reader, start=2):
                if len(reasons) >= MAX_REASONS:
                    break
                try:
                    day = date.fromisoformat((row["date"] or "").strip())
                except ValueError:
                    reasons.append(f"line {line}: date is not YYYY-MM-DD")
                    continue
                values = {
                    name: _number(row.get(name), name, line, reasons)
                    for name in ("open", "high", "low", "close", "volume")
                }
                if any(v is None for v in values.values()):
                    continue
                if day in bars:
                    reasons.append(f"line {line}: the date {day} appears twice")
                    continue
                midnight = datetime.min.time()
                start = datetime.combine(day, midnight, tzinfo=zone)
                end = datetime.combine(day + timedelta(days=1), midnight, tzinfo=zone)
                start_ns = int(start.astimezone(UTC).timestamp()) * NS_PER_SECOND
                end_ns = int(end.astimezone(UTC).timestamp()) * NS_PER_SECOND
                try:
                    bars[day] = MarketBar(
                        instrument_id=instrument_id,
                        provider_id=PROVIDER_ID,
                        feed_id=FEED_ID,
                        quality=quality,
                        timeframe_seconds=DAILY_SECONDS,
                        bar_start_ns=start_ns,
                        bar_end_ns=end_ns,
                        open=values["open"],  # type: ignore[arg-type]
                        high=values["high"],  # type: ignore[arg-type]
                        low=values["low"],  # type: ignore[arg-type]
                        close=values["close"],  # type: ignore[arg-type]
                        volume=values["volume"],  # type: ignore[arg-type]
                        vwap=None,
                        trade_count=None,
                        adjustment_mode=adjustment,
                        aggregation_origin=AggregationOrigin.MANUAL_IMPORTED,
                        session_kind=SessionKind.REGULAR,
                        revision=1,
                        settlement_state=settlement_state(end_ns, now_ns),
                        received_at_ns=now_ns,
                        last_observed_at_ns=now_ns,
                    )
                except InvalidMarketDataError as exc:
                    reasons.append(f"line {line}: {exc}")
        except csv.Error as exc:
            reasons.append(f"the file is not readable CSV: {exc}")
        except UnicodeDecodeError:
            reasons.append("the file is not UTF-8")
    if reasons:
        raise ImportRefused(reasons)
    if not bars:
        raise ImportRefused(["the file has no data rows"])
    first, last = min(bars), max(bars)
    if (first, last) != (manifest.first_row_date, manifest.last_row_date):
        declared = f"{manifest.first_row_date}..{manifest.last_row_date}"
        raise ImportRefused([f"the manifest declares {declared} but the rows run {first}..{last}"])
    return [bars[d] for d in sorted(bars)]


async def _check_instrument(
    session: AsyncSession, instrument_id: uuid.UUID, manifest: ImportManifest
) -> None:
    if manifest.market.strip().upper() not in BIST_MARKETS:
        raise ImportRefused(
            [f"this importer stores Borsa Istanbul files; the market is {manifest.market!r}"]
        )
    instrument = await session.get(Instrument, instrument_id)
    if instrument is None:
        raise ImportRefused(["no instrument has the given id"])
    venue = None
    if instrument.primary_venue_id:
        venue = await session.get(Venue, instrument.primary_venue_id)
    if venue is None or venue.mic != BIST_MIC:
        raise ImportRefused([f"the instrument does not trade on {BIST_MIC}"])
    if instrument.display_symbol.upper() != manifest.symbol.strip().upper():
        raise ImportRefused(
            [
                f"the manifest's symbol {manifest.symbol!r} is not the instrument's "
                f"{instrument.display_symbol!r}"
            ]
        )


async def import_manual_csv(
    factory: async_sessionmaker[AsyncSession],
    store: HistoricalBarStore,
    *,
    csv_path: Path,
    manifest_path: Path,
    instrument_id: uuid.UUID,
    now: datetime,
    accepted_dir: Path,
    rejected_dir: Path,
    official: bool = False,
    dry_run: bool = False,
) -> ImportReport:
    """Validate the pair, store its bars, and move the pair to ``accepted/`` (or to ``rejected/``
    with the reasons). The pair moves only AFTER the bars are stored, so a crash in between leaves
    the file where it was and a rerun stores the same bars again (content-addressed: nothing
    duplicates). With ``dry_run`` every check runs and nothing is stored or moved."""

    report = ImportReport(accepted=False, data_file=csv_path.name)
    try:
        content = await asyncio.to_thread(csv_path.read_bytes)
        report.content_sha256 = hashlib.sha256(content).hexdigest()
    except OSError as exc:
        report.reasons = [f"the data file cannot be read: {type(exc).__name__}"]
        return report  # nothing to move: the file is not there to be rejected
    quality = (
        MarketDataQuality.OFFICIAL_DELAYED_MANUAL if official else MarketDataQuality.MANUAL_IMPORTED
    )
    report.quality = quality.value
    try:
        manifest = await asyncio.to_thread(load_manifest, manifest_path)
        report.symbol, report.adjustment = manifest.symbol, manifest.adjustment.value
        async with factory() as session:
            await _check_instrument(session, instrument_id, manifest)
        bars = await asyncio.to_thread(
            parse_rows, csv_path, manifest, instrument_id=instrument_id, now=now, quality=quality
        )
        report.instrument_id = str(instrument_id)
        report.rows = len(bars)
        report.first_date = str(manifest.first_row_date)
        report.last_date = str(manifest.last_row_date)
        if dry_run:
            return report
        series: dict[str, Any] = {
            "instrument_id": instrument_id,
            "provider_id": PROVIDER_ID,
            "feed_id": FEED_ID,
            "timeframe_seconds": DAILY_SECONDS,
            "adjustment_mode": bars[0].adjustment_mode.value,
        }
        async with factory() as session:
            previous = await repo.coverage_quality(session, **series)
        result = await ingest_bars(
            factory,
            store,
            bars,
            now=now,
            request=IngestRequest(
                window_start_ns=bars[0].bar_start_ns,
                window_end_ns=bars[-1].bar_end_ns,
                request_count=0,
            ),
        )
        report.bars_written = result.bars_written
        if previous is not None and previous in _CLAIM_ORDER:
            # the coverage row now carries THIS file's label; a series that holds a lower-claim
            # file keeps the lower label, however the files arrived
            lower = min(previous, quality.value, key=_CLAIM_ORDER.index)
            async with factory() as session:
                await repo.set_coverage_quality(session, quality=lower, **series)
                await session.commit()
            report.series_quality = lower
        else:
            report.series_quality = quality.value
    except ImportRefused as refused:
        report.reasons = refused.reasons
        if dry_run:
            return report
        await asyncio.to_thread(
            reject_import,
            csv_path,
            manifest_path,
            rejected_dir=rejected_dir,
            reason="\n".join(refused.reasons),
        )
        return report
    moved, _ = await asyncio.to_thread(
        accept_import, csv_path, manifest_path, accepted_dir=accepted_dir
    )
    report.accepted, report.stored_at = True, str(moved)
    return report
