"""Reference observations: ECB euro reference rates and U.S. Treasury par yields
(M4.30, M4.31, M4.53, M4.96, M4.107, M4.108).

These are DATED reference values, not market prices: the natural key is the observation date
(no invented midnight, no invented 16:00 publication time), and nothing here is a ``MarketBar``.
The parsers are pure and treat their input as untrusted; the column layouts follow the sources'
public documentation as the project understood it and were never checked against a live file.

Persistence follows M4.108: the same provider/series/date with a changed value becomes a NEW
revision (the old one is kept), an unchanged value only moves ``last_seen_at``.
"""

from __future__ import annotations

import csv
import io
import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.instruments.parsers.common import (
    ParseResult,
    ParseWarning,
    SchemaMismatchError,
    decode_text,
)
from trading_platform.marketdata.db_models import ReferenceObservation, ReferenceSeries
from trading_platform.marketdata.enums import MarketDataQuality

ECB_PROVIDER = "ecb"
TREASURY_PROVIDER = "us_treasury"


@dataclass(frozen=True)
class ReferenceRecord:
    provider_id: str
    series_key: str
    display_name: str
    frequency: str
    unit: str
    observation_date: date
    value: Decimal


# -- parsers ----------------------------------------------------------------------------------
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_ECB_OBS_REQUIRED = (
    "CURRENCY",
    "CURRENCY_DENOM",
    "EXR_TYPE",
    "EXR_SUFFIX",
    "TIME_PERIOD",
    "OBS_VALUE",
)


def parse_ecb_observations(data: bytes) -> ParseResult[ReferenceRecord]:
    """Daily EUR reference rates (``EXR.D.<ccy>.EUR.SP00.A``) from SDMX ``csvdata``."""

    text = decode_text(data)
    reader = csv.reader(io.StringIO(text))
    try:
        header = [cell.strip().upper() for cell in next(reader)]
    except StopIteration as exc:
        raise SchemaMismatchError("no header row") from exc
    missing = [name for name in _ECB_OBS_REQUIRED if name not in header]
    if missing:
        raise SchemaMismatchError(f"ECB observation header is missing: {', '.join(missing)}")
    index = {name: position for position, name in enumerate(header)}

    def cell(row: list[str], name: str) -> str:
        position = index[name]
        return row[position].strip() if position < len(row) else ""

    result: ParseResult[ReferenceRecord] = ParseResult()
    for line, row in enumerate(reader, start=2):
        if not any(part.strip() for part in row):
            continue
        result.total_rows += 1
        try:
            if (
                cell(row, "CURRENCY_DENOM").upper() != "EUR"
                or cell(row, "EXR_TYPE").upper() != "SP00"
                or cell(row, "EXR_SUFFIX").upper() != "A"
            ):
                result.total_rows -= 1  # another series (cross rate, end-of-period): out of scope
                continue
            currency = cell(row, "CURRENCY").upper()
            if not _CURRENCY.match(currency) or currency == "EUR":
                raise ValueError(f"invalid currency {currency!r}")
            raw_value = cell(row, "OBS_VALUE")
            if raw_value == "":
                # ECB marks a non-publication day with an empty value: absent, never zero
                result.total_rows -= 1
                continue
            value = Decimal(raw_value)
            if not value.is_finite() or value <= 0:
                raise ValueError(f"implausible rate {raw_value!r}")
            result.records.append(
                ReferenceRecord(
                    provider_id=ECB_PROVIDER,
                    series_key=f"EUR_{currency}",
                    display_name=f"EUR/{currency} (ECB reference rate)",
                    frequency="DAILY_WORKING_DAY",
                    unit=f"{currency} per EUR",
                    observation_date=date.fromisoformat(cell(row, "TIME_PERIOD")),
                    value=value,
                )
            )
        except (ValueError, InvalidOperation) as exc:
            result.unparsable += 1
            result.warnings.append(ParseWarning("INVALID_ROW", f"line {line}: {exc}", line))
    return result


_TENORS = {
    "1 MO": "1M",
    "2 MO": "2M",
    "3 MO": "3M",
    "4 MO": "4M",
    "6 MO": "6M",
    "1 YR": "1Y",
    "2 YR": "2Y",
    "3 YR": "3Y",
    "5 YR": "5Y",
    "7 YR": "7Y",
    "10 YR": "10Y",
    "20 YR": "20Y",
    "30 YR": "30Y",
}


def parse_treasury_par_yields(data: bytes) -> ParseResult[ReferenceRecord]:
    """The daily par-yield-curve CSV: ``Date,1 Mo,2 Mo,...,30 Yr`` with ``MM/DD/YYYY`` dates.
    A blank cell means "not published for that tenor that day": skipped, never zero."""

    text = decode_text(data)
    reader = csv.reader(io.StringIO(text))
    try:
        header = [cell.strip() for cell in next(reader)]
    except StopIteration as exc:
        raise SchemaMismatchError("no header row") from exc
    upper = [name.upper() for name in header]
    if "DATE" not in upper:
        raise SchemaMismatchError("Treasury header has no Date column")
    tenor_columns = {i: _TENORS[name] for i, name in enumerate(upper) if name in _TENORS}
    if not tenor_columns:
        raise SchemaMismatchError("Treasury header has no recognized tenor columns")
    date_column = upper.index("DATE")

    result: ParseResult[ReferenceRecord] = ParseResult()
    for line, row in enumerate(reader, start=2):
        if not any(part.strip() for part in row):
            continue
        result.total_rows += 1
        try:
            observed = datetime.strptime(row[date_column].strip(), "%m/%d/%Y").date()
            produced = 0
            for position, tenor in tenor_columns.items():
                raw = row[position].strip() if position < len(row) else ""
                if raw == "":
                    continue
                value = Decimal(raw)
                if not value.is_finite() or value < -5 or value > 100:  # yields may be negative
                    raise ValueError(f"implausible yield {raw!r} for {tenor}")
                result.records.append(
                    ReferenceRecord(
                        provider_id=TREASURY_PROVIDER,
                        series_key=f"UST_PAR_{tenor}",
                        display_name=f"U.S. Treasury par yield {tenor}",
                        frequency="DAILY",
                        unit="percent",
                        observation_date=observed,
                        value=value,
                    )
                )
                produced += 1
            if produced == 0:
                result.total_rows -= 1  # a dated row with no published tenor: nothing to store
        except (ValueError, InvalidOperation, IndexError) as exc:
            result.unparsable += 1
            result.warnings.append(ParseWarning("INVALID_ROW", f"line {line}: {exc}", line))
    return result


# -- persistence ------------------------------------------------------------------------------
@dataclass
class ReferenceWrite:
    new: int = 0
    revised: int = 0
    unchanged: int = 0


async def ensure_series(
    session: AsyncSession, record: ReferenceRecord, quality: MarketDataQuality
) -> ReferenceSeries:
    series = (
        await session.execute(
            select(ReferenceSeries).where(
                ReferenceSeries.provider_id == record.provider_id,
                ReferenceSeries.series_key == record.series_key,
            )
        )
    ).scalar_one_or_none()
    if series is None:
        series = ReferenceSeries(
            provider_id=record.provider_id,
            series_key=record.series_key,
            display_name=record.display_name,
            frequency=record.frequency,
            unit=record.unit,
            quality=quality.value,
        )
        session.add(series)
        await session.flush()
    return series


async def write_observations(
    session: AsyncSession,
    records: Iterable[ReferenceRecord],
    *,
    now: datetime,
    quality: MarketDataQuality = MarketDataQuality.OFFICIAL_REFERENCE,
) -> ReferenceWrite:
    """Idempotent: re-writing the same values changes only ``last_seen_at``. A CHANGED value
    for an existing date adds ``revision + 1``; the earlier revision stays exactly as it was."""

    outcome = ReferenceWrite()
    series_cache: dict[tuple[str, str], ReferenceSeries] = {}
    for record in records:
        key = (record.provider_id, record.series_key)
        if key not in series_cache:
            series_cache[key] = await ensure_series(session, record, quality)
        series = series_cache[key]
        latest = (
            await session.execute(
                select(ReferenceObservation)
                .where(
                    ReferenceObservation.series_id == series.series_id,
                    ReferenceObservation.observation_date == record.observation_date,
                    ReferenceObservation.provider_id == record.provider_id,
                )
                .order_by(ReferenceObservation.revision.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if latest is None:
            outcome.new += 1
            revision = 1
        elif latest.value == record.value:
            latest.last_seen_at = now
            outcome.unchanged += 1
            continue
        else:
            outcome.revised += 1
            revision = latest.revision + 1
        session.add(
            ReferenceObservation(
                series_id=series.series_id,
                observation_date=record.observation_date,
                provider_id=record.provider_id,
                revision=revision,
                value=record.value,
                first_seen_at=now,
                last_seen_at=now,
                quality=quality.value,
            )
        )
        await session.flush()
    return outcome


async def read_observations(
    session: AsyncSession,
    series_id: uuid.UUID,
    *,
    start: date | None = None,
    end: date | None = None,
    as_known_at: datetime | None = None,
) -> Sequence[ReferenceObservation]:
    """The latest revision per date (inclusive range). With ``as_known_at`` only revisions that
    were already known then are considered (first seen, and available if the source says when)."""

    query = select(ReferenceObservation).where(ReferenceObservation.series_id == series_id)
    if start is not None:
        query = query.where(ReferenceObservation.observation_date >= start)
    if end is not None:
        query = query.where(ReferenceObservation.observation_date <= end)
    if as_known_at is not None:
        query = query.where(ReferenceObservation.first_seen_at <= as_known_at).where(
            (ReferenceObservation.source_available_at.is_(None))
            | (ReferenceObservation.source_available_at <= as_known_at)
        )
    rows = (
        (await session.execute(query.order_by(ReferenceObservation.observation_date)))
        .scalars()
        .all()
    )
    latest: dict[date, ReferenceObservation] = {}
    for row in rows:
        current = latest.get(row.observation_date)
        if current is None or row.revision > current.revision:
            latest[row.observation_date] = row
    return [latest[d] for d in sorted(latest)]
