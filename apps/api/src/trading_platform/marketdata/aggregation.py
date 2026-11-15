"""Derived timeframes from 1-minute bars (M4.45-M4.48).

* buckets are half-open ``[start, end)`` and aligned to the epoch (UTC), which matches every
  intraday timeframe M4 derives (5m/15m/30m/1h/4h). Session-aligned and daily bars are NOT built
  here: they need a calendar (M4.43) and stay provider-native until one exists;
* a bucket is derived only when every expected 1m bar is present (``min_coverage=1`` by
  default). A partially covered bucket is REPORTED as skipped, never filled: no forward fill and
  no smoothing, because a missing minute can mean closed, no trades, a feed gap or a provider
  limit and those are different facts (M4.48);
* open/close are the first/last constituent by time, high/low the extremes, volume and trade
  count are sums (a bucket whose constituents do not all carry a trade count has none), and VWAP
  is the volume-weighted mean of the constituents' VWAPs, ``None`` when volume is zero or any
  constituent lacks one (M4.47).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from trading_platform.marketdata.enums import (
    AggregationOrigin,
    BarSettlementState,
    MarketDataQuality,
    SessionKind,
)
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar, ratio

BASE_TIMEFRAME_SECONDS = 60
DERIVABLE_TIMEFRAMES = (300, 900, 1800, 3600, 14400)  # 5m 15m 30m 1h 4h
AGGREGATION_VERSION = "1"


class AggregationError(ValueError):
    pass


@dataclass
class DerivedResult:
    bars: list[MarketBar] = field(default_factory=list)
    skipped_buckets: list[int] = field(default_factory=list)  # bar_start_ns of partial buckets


def bucket_start_ns(event_ns: int, timeframe_seconds: int) -> int:
    span = timeframe_seconds * NS_PER_SECOND
    return event_ns - (event_ns % span)


def _series_key(bar: MarketBar) -> tuple[object, ...]:
    return (
        bar.instrument_id,
        bar.provider_id,
        bar.feed_id,
        bar.adjustment_mode,
    )


def derive_bars(
    base_bars: Iterable[MarketBar],
    timeframe_seconds: int,
    *,
    now_ns: int,
    min_coverage: Decimal = Decimal(1),
) -> DerivedResult:
    """Aggregate ONE series of 1m bars (same instrument/provider/feed/adjustment)
    into ``timeframe_seconds`` bars. Mixed series are refused: sources are never blended
    silently (M4.109)."""

    if timeframe_seconds not in DERIVABLE_TIMEFRAMES:
        raise AggregationError(f"cannot derive {timeframe_seconds}s bars from 1m bars")
    bars = sorted(base_bars, key=lambda b: b.bar_start_ns)
    if not bars:
        return DerivedResult()
    if len({_series_key(b) for b in bars}) != 1:
        raise AggregationError("bars from different series must not be aggregated together")
    if any(b.timeframe_seconds != BASE_TIMEFRAME_SECONDS for b in bars):
        raise AggregationError("only 1m bars can be aggregated")
    if len({b.bar_start_ns for b in bars}) != len(bars):
        raise AggregationError("duplicate 1m bars: deduplicate to one revision per minute first")

    per_bucket = timeframe_seconds // BASE_TIMEFRAME_SECONDS
    buckets: dict[int, list[MarketBar]] = defaultdict(list)
    for bar in bars:
        buckets[bucket_start_ns(bar.bar_start_ns, timeframe_seconds)].append(bar)

    result = DerivedResult()
    for start, members in sorted(buckets.items()):
        if Decimal(len(members)) / Decimal(per_bucket) < min_coverage:
            result.skipped_buckets.append(start)
            continue
        result.bars.append(_combine(start, timeframe_seconds, members, now_ns))
    return result


def _combine(
    start: int, timeframe_seconds: int, members: Sequence[MarketBar], now_ns: int
) -> MarketBar:
    first, last = members[0], members[-1]
    volume = sum((m.volume for m in members), Decimal(0))
    counts = [m.trade_count for m in members]
    vwap: Decimal | None = None
    if volume > 0 and all(m.vwap is not None for m in members):
        notional = sum((m.vwap * m.volume for m in members if m.vwap is not None), Decimal(0))
        vwap = ratio(notional, volume)
    return MarketBar(
        instrument_id=first.instrument_id,
        provider_id=first.provider_id,
        feed_id=first.feed_id,
        quality=MarketDataQuality.DERIVED_LOCAL,
        timeframe_seconds=timeframe_seconds,
        bar_start_ns=start,
        bar_end_ns=start + timeframe_seconds * NS_PER_SECOND,
        open=first.open,
        high=max(m.high for m in members),
        low=min(m.low for m in members),
        close=last.close,
        volume=volume,
        vwap=vwap,
        trade_count=sum(c for c in counts if c is not None) if None not in counts else None,
        adjustment_mode=first.adjustment_mode,
        aggregation_origin=AggregationOrigin.DERIVED_LOCAL,
        # a bucket spanning several session kinds (e.g. pre-market into regular) has no honest
        # single kind, so it says UNKNOWN rather than borrowing the first one's
        session_kind=(
            first.session_kind
            if len({m.session_kind for m in members}) == 1
            else SessionKind.UNKNOWN
        ),
        revision=1,
        # a derived bar is only as settled as its least settled input
        settlement_state=(
            BarSettlementState.PROVISIONAL
            if any(m.settlement_state is not BarSettlementState.SETTLED_BY_POLICY for m in members)
            else BarSettlementState.SETTLED_BY_POLICY
        ),
        received_at_ns=now_ns,
        last_observed_at_ns=max(m.last_observed_at_ns for m in members),
    )
