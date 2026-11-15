"""Split-adjusted bars derived locally from RAW bars and stored corporate actions (CLOSEOUT 04-06;
M4.8, M4.40, M4.41; ADR-0085).

RAW stays the source of record: nothing here writes, changes or deletes a RAW bar. The adjusted
bars are a SEPARATE series under ``AdjustmentMode.DERIVED_CUSTOM`` with
``AggregationOrigin.DERIVED_LOCAL``, so they cannot collide with RAW or with a provider's own
``SPLIT_ADJUSTED`` series (M4.40: "raw and adjusted keys differ").

What is applied, and what is not:

* Only SPLITS (forward and reverse) are applied: for them the provider states ``old_rate`` and
  ``new_rate`` and the effect on price and volume is arithmetic. A 4-for-1 forward split
  (``new_rate`` 4, ``old_rate`` 1) divides every earlier price by 4 and multiplies every earlier
  volume by 4. Cash and stock dividends, spin-offs, mergers and the rest are COUNTED and reported
  as not applied: the documentation does not define the adjustment they would need, and this build
  does not invent one (a provider's own dividend- or all-adjusted series is a different series,
  fetched with the provider's ``adjustment`` option).
* A bar is adjusted for every split whose effective date is AFTER the bar's own trading date in the
  exchange's time zone (a bar on the ex-date already trades at the new price).
* Point in time: with ``known_at`` only actions this system had SEEN by then
  (``first_seen_at``) are applied, never an action announced later.
* A rebuild after a new split changes the values of old bars: each changed bar is stored as the next
  REVISION of the same logical bar (the highest revision wins on read, M4.14); an unchanged bar is
  left alone, so a rebuild with nothing new writes nothing.
* Arithmetic is exact ``Decimal`` division at the context's 28 significant digits; the OHLC
  invariants are preserved because every price is divided by the same positive factor.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.corporate_actions import SPLIT_TYPES
from trading_platform.marketdata.db_models import CorporateActionRow
from trading_platform.marketdata.enums import AdjustmentMode, AggregationOrigin
from trading_platform.marketdata.ingest import IngestRequest, ingest_bars
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar
from trading_platform.marketdata.parquet_store import HistoricalBarStore

DEFAULT_ZONE = "America/New_York"  # U.S. equities: the exchange's trading date


@dataclass(frozen=True)
class SplitEvent:
    action_id: str
    effective_date: date
    ratio: Decimal  # shares after per share before: 4 = 4-for-1, 0.1 = 1-for-10 reverse


def split_events(rows: Iterable[CorporateActionRow]) -> tuple[list[SplitEvent], list[str]]:
    """The usable splits among ``rows`` and a reason for each that is not usable."""

    events: list[SplitEvent] = []
    skipped: list[str] = []
    for row in rows:
        if row.action_type not in {t.value for t in SPLIT_TYPES}:
            continue
        if row.effective_date is None:
            skipped.append(f"{row.provider_action_id}: a split with no effective date")
            continue
        if row.old_rate is None or row.new_rate is None or row.old_rate <= 0 or row.new_rate <= 0:
            skipped.append(f"{row.provider_action_id}: a split without positive rates")
            continue
        events.append(
            SplitEvent(row.provider_action_id, row.effective_date, row.new_rate / row.old_rate)
        )
    return sorted(events, key=lambda e: (e.effective_date, e.action_id)), skipped


def trading_date(bar_start_ns: int, zone: str = DEFAULT_ZONE) -> date:
    moment = datetime.fromtimestamp(bar_start_ns / NS_PER_SECOND, tz=UTC)
    return moment.astimezone(ZoneInfo(zone)).date()


def factor_for(bar_date: date, events: Sequence[SplitEvent]) -> Decimal:
    """The product of the ratios of every split that takes effect AFTER ``bar_date``."""

    factor = Decimal(1)
    for event in events:
        if event.effective_date > bar_date:
            factor *= event.ratio
    return factor


def adjust_bar(bar: MarketBar, factor: Decimal, *, revision: int, observed_at_ns: int) -> MarketBar:
    """``bar`` as it would have traded had every split in ``factor`` already happened."""

    return replace(
        bar,
        open=bar.open / factor,
        high=bar.high / factor,
        low=bar.low / factor,
        close=bar.close / factor,
        volume=bar.volume * factor,
        vwap=None if bar.vwap is None else bar.vwap / factor,
        adjustment_mode=AdjustmentMode.DERIVED_CUSTOM,
        aggregation_origin=AggregationOrigin.DERIVED_LOCAL,
        revision=revision,
        last_observed_at_ns=observed_at_ns,
    )


def _same_values(a: MarketBar, b: MarketBar) -> bool:
    return (a.open, a.high, a.low, a.close, a.volume, a.vwap) == (
        b.open,
        b.high,
        b.low,
        b.close,
        b.volume,
        b.vwap,
    )


@dataclass
class AdjustedBuildResult:
    raw_bars: int = 0
    adjusted_bars: int = 0  # bars whose values differ from RAW (a split lies after them)
    written: int = 0
    new: int = 0
    revised: int = 0
    unchanged: int = 0
    splits_applied: list[str] = field(default_factory=list)
    not_applied: dict[str, int] = field(default_factory=dict)  # action type -> how many are known
    notes: list[str] = field(default_factory=list)


async def build_split_adjusted_series(
    factory: async_sessionmaker[AsyncSession],
    store: HistoricalBarStore,
    *,
    instrument_id: uuid.UUID,
    provider_id: str,
    feed_id: str,
    timeframe_seconds: int,
    start_ns: int,
    end_ns: int,
    now: datetime,
    known_at: datetime | None = None,
    zone: str = DEFAULT_ZONE,
) -> AdjustedBuildResult:
    """Derive and store the split-adjusted series for ``[start_ns, end_ns)``. RAW is only read."""

    result = AdjustedBuildResult()
    raw = await asyncio.to_thread(
        store.read_bars,
        provider_id=provider_id,
        feed_id=feed_id,
        timeframe_seconds=timeframe_seconds,
        instrument_id=instrument_id,
        start_ns=start_ns,
        end_ns=end_ns,
        adjustment_mode=AdjustmentMode.RAW,
    )
    result.raw_bars = len(raw)
    async with factory() as session:
        known = await repo.corporate_actions_for(session, instrument_id, known_at=known_at)
    events, skipped = split_events(known)
    result.notes.extend(skipped)
    result.splits_applied = [
        f"{e.action_id} (x{e.ratio.normalize()} from {e.effective_date})" for e in events
    ]
    for row in known:
        if row.action_type not in {t.value for t in SPLIT_TYPES}:
            result.not_applied[row.action_type] = result.not_applied.get(row.action_type, 0) + 1
    if result.not_applied:
        result.notes.append(
            "not applied (this build adjusts splits only): "
            + ", ".join(f"{k} ({n})" for k, n in sorted(result.not_applied.items()))
        )
    if not raw:
        result.notes.append("there are no RAW bars in the range: nothing to adjust")
        return result

    existing = {
        bar.bar_start_ns: bar
        for bar in await asyncio.to_thread(
            store.read_bars,
            provider_id=provider_id,
            feed_id=feed_id,
            timeframe_seconds=timeframe_seconds,
            instrument_id=instrument_id,
            start_ns=start_ns,
            end_ns=end_ns,
            adjustment_mode=AdjustmentMode.DERIVED_CUSTOM,
        )
    }
    observed_ns = int(now.timestamp()) * NS_PER_SECOND
    to_write: list[MarketBar] = []
    for bar in raw:
        factor = factor_for(trading_date(bar.bar_start_ns, zone), events)
        if factor != 1:
            result.adjusted_bars += 1
        before = existing.get(bar.bar_start_ns)
        candidate = adjust_bar(
            bar,
            factor,
            revision=1 if before is None else before.revision + 1,
            observed_at_ns=observed_ns,
        )
        if before is None:
            result.new += 1
        elif _same_values(before, candidate):
            result.unchanged += 1
            continue
        else:
            result.revised += 1
        to_write.append(candidate)
    if to_write:
        ingested = await ingest_bars(
            factory,
            store,
            to_write,
            now=now,
            request=IngestRequest(window_start_ns=start_ns, window_end_ns=end_ns, request_count=0),
        )
        result.written = ingested.bars_written
    return result
