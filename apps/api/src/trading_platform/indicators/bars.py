"""The boundary between M4 canonical bars and the indicator engine (M6.6, M6.13-M6.16).

M4 Decimal -> explicit float64 -> engine. The canonical Decimal values are never modified; the
float columns are a derived computation input. Data-quality facts travel beside the numbers as
per-bar flags, so an indicator value can be mathematically fine and still marked degraded.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Sequence
from dataclasses import dataclass

from trading_platform.indicators.registry import BarColumns
from trading_platform.marketdata.enums import BarSettlementState
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar

NS_PER_DAY = 86_400 * NS_PER_SECOND


@dataclass(frozen=True)
class BarFlags:
    """Quality facts about ONE bar (M6.13)."""

    provisional: bool = False  # the live, still-forming bar (M6.16)
    revised: bool = False  # a settled bar that was later revised (M6.85)
    gap_before: bool = False  # a known source gap lies between the previous bar and this one


Interval = tuple[int, int]  # [start_ns, end_ns)


def bar_flags(bars: Sequence[MarketBar], gaps: Iterable[Interval] = ()) -> list[BarFlags]:
    """Flags from M4 bar state and known M4 gaps.

    A gap taints the bar that FOLLOWS it (M6.14): the engine receives the actual bar sequence and
    never fills the hole, but everything computed across it is marked. Expected closures (nights,
    weekends, holidays) are not gaps because M4 never records them as gaps (M6.15)."""

    known = sorted(gaps)
    flags: list[BarFlags] = []
    for index, bar in enumerate(bars):
        gap_before = False
        if index > 0 and known:
            lower, upper = bars[index - 1].bar_end_ns, bar.bar_start_ns
            gap_before = any(start < upper and lower < end for start, end in known)
        flags.append(
            BarFlags(
                provisional=bar.settlement_state is BarSettlementState.PROVISIONAL,
                revised=bar.settlement_state is BarSettlementState.REVISED_AFTER_SETTLEMENT,
                gap_before=gap_before,
            )
        )
    return flags


def columns_from_market_bars(
    bars: Sequence[MarketBar],
    anchors: Sequence[Hashable] | None = None,
    *,
    has_volume: bool = True,
) -> BarColumns:
    """The explicit Decimal -> float64 conversion. ``has_volume=False`` (the source reports no
    volume at all) leaves the volume column absent, so volume indicators refuse the series
    instead of running on a made-up 0 or 1."""

    _require_one_lineage(bars)
    return BarColumns(
        open=[float(b.open) for b in bars],
        high=[float(b.high) for b in bars],
        low=[float(b.low) for b in bars],
        close=[float(b.close) for b in bars],
        volume=[float(b.volume) for b in bars] if has_volume else None,
        anchors=anchors,
    )


def utc_day_anchors(bars: Sequence[MarketBar]) -> list[int]:
    """VWAP anchors for CONTINUOUS (crypto) series: the UTC day (M4 configures the boundary).
    Equity sessions must come from M4 calendar data, never from this and never from the browser's
    midnight (M6.53)."""

    return [b.bar_start_ns // NS_PER_DAY for b in bars]


def _require_one_lineage(bars: Sequence[MarketBar]) -> None:
    """An indicator series is ONE provider/feed/timeframe/adjustment lineage: sources are never
    blended (M4), and mixing timeframes or adjustments would make the numbers meaningless."""

    if not bars:
        return
    first = bars[0]
    key = (first.instrument_id, first.provider_id, first.feed_id, first.timeframe_seconds)
    for bar in bars:
        if (bar.instrument_id, bar.provider_id, bar.feed_id, bar.timeframe_seconds) != key:
            raise ValueError("indicator input mixes instruments, providers, feeds or timeframes")
        if bar.adjustment_mode is not first.adjustment_mode:
            raise ValueError("indicator input mixes adjustment modes")
    starts = [b.bar_start_ns for b in bars]
    if any(later <= earlier for earlier, later in zip(starts, starts[1:], strict=False)):
        raise ValueError("indicator input bars must be strictly increasing in time")
