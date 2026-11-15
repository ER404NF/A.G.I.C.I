"""Local 1-minute bar construction from trades (M4.11, M4.12, M4.14, M4.24).

``build_bars_from_trades`` is the pure core: given the EFFECTIVE trades (already deduplicated and
corrected, see ``dedup.resolve_trades``) it builds half-open ``[start, end)`` bars.
``TickBarBuilder`` wraps it for a live stream: it keeps the trades of recent buckets so a
late trade or a correction REBUILDS the affected bar exactly (revision + 1) instead of
patching it approximately.

Bars built here are ``LIVE_AGGREGATED`` / ``DERIVED_LOCAL`` and never overwrite a provider's own
candle: the two may coexist for validation (M4.24). A bucket with no trades produces NO bar, so
nothing is forward filled.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from decimal import Decimal
from uuid import UUID

from trading_platform.marketdata.dedup import resolve_trades
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    BarSettlementState,
    MarketDataQuality,
    SessionKind,
    TradeStatus,
)
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar, MarketTrade, ratio
from trading_platform.marketdata.settlement import DEFAULT_SETTLE_AFTER_SECONDS, settlement_state

SessionClassifier = Callable[[int], SessionKind]


def unknown_session(_: int) -> SessionKind:
    return SessionKind.UNKNOWN  # no calendar wired yet: never claim REGULAR


def continuous_session(_: int) -> SessionKind:
    return SessionKind.CONTINUOUS_24_7  # crypto (M4.25)


def build_bars_from_trades(
    trades: Iterable[MarketTrade],
    timeframe_seconds: int,
    *,
    now_ns: int,
    session_of: SessionClassifier = unknown_session,
    revision_of: Callable[[int], int] = lambda _start: 1,
    settle_after_seconds: int = DEFAULT_SETTLE_AFTER_SECONDS,
    revised_starts: frozenset[int] = frozenset(),
) -> list[MarketBar]:
    span = timeframe_seconds * NS_PER_SECOND
    buckets: dict[int, list[MarketTrade]] = defaultdict(list)
    for trade in trades:
        if trade.status is not TradeStatus.ACTIVE and trade.status is not TradeStatus.CORRECTED:
            continue
        buckets[trade.event_time_ns - trade.event_time_ns % span].append(trade)

    bars: list[MarketBar] = []
    for start, members in sorted(buckets.items()):
        ordered = sorted(members, key=lambda t: (t.event_time_ns, t.received_at_ns))
        volume = sum((t.size for t in ordered), Decimal(0))
        notional = sum((t.price * t.size for t in ordered), Decimal(0))
        first = ordered[0]
        bars.append(
            MarketBar(
                instrument_id=first.instrument_id,
                provider_id=first.provider_id,
                feed_id=first.feed_id,
                quality=MarketDataQuality.DERIVED_LOCAL,
                timeframe_seconds=timeframe_seconds,
                bar_start_ns=start,
                bar_end_ns=start + span,
                open=ordered[0].price,
                high=max(t.price for t in ordered),
                low=min(t.price for t in ordered),
                close=ordered[-1].price,
                volume=volume,
                vwap=ratio(notional, volume) if volume > 0 else None,
                trade_count=len(ordered),
                adjustment_mode=AdjustmentMode.RAW,
                aggregation_origin=AggregationOrigin.LIVE_AGGREGATED,
                session_kind=session_of(start),
                revision=revision_of(start),
                settlement_state=settlement_state(
                    start + span,
                    now_ns,
                    settle_after_seconds=settle_after_seconds,
                    revised_after_settlement=start in revised_starts,
                ),
                received_at_ns=now_ns,
                last_observed_at_ns=max(t.received_at_ns for t in ordered),
            )
        )
    return bars


class TickBarBuilder:
    """Live builder for ONE (instrument, provider, feed) trade stream."""

    def __init__(
        self,
        instrument_id: UUID,
        *,
        timeframe_seconds: int = 60,
        session_of: SessionClassifier = unknown_session,
        settle_after_seconds: int = DEFAULT_SETTLE_AFTER_SECONDS,
        retain_buckets: int = 30,
    ) -> None:
        self._instrument_id = instrument_id
        self._timeframe = timeframe_seconds
        self._span = timeframe_seconds * NS_PER_SECOND
        self._session_of = session_of
        self._settle_after = settle_after_seconds
        self._retain = retain_buckets
        self._arrival: list[MarketTrade] = []  # every event in arrival order (bounded)
        self._revision: dict[int, int] = {}
        self._emitted: dict[int, MarketBar] = {}
        self._settled: set[int] = set()

    def _bucket(self, ns: int) -> int:
        return ns - ns % self._span

    def add(self, event: MarketTrade, *, now_ns: int) -> list[MarketBar]:
        """Feed one trade event (including corrections and cancels); returns the bars that
        CHANGED as a result (a new bar, or a revision of an earlier one)."""

        if event.instrument_id != self._instrument_id:
            raise ValueError("trade belongs to a different instrument")
        self._arrival.append(event)
        resolved = resolve_trades(self._arrival)
        touched = {self._bucket(event.event_time_ns)}
        touched.update(self._bucket(ns) for ns in resolved.affected_event_ns)
        changed = self._rebuild(sorted(touched), resolved.trades, now_ns)
        self._prune()
        return changed

    def _rebuild(
        self, starts: Iterable[int], effective: Sequence[MarketTrade], now_ns: int
    ) -> list[MarketBar]:
        changed: list[MarketBar] = []
        for start in starts:
            inside = [t for t in effective if self._bucket(t.event_time_ns) == start]
            previous = self._emitted.get(start)
            if not inside:
                self._emitted.pop(start, None)  # every trade of the bucket was cancelled
                continue
            revision: int = self._revision.get(start, 0) + 1
            (bar,) = build_bars_from_trades(
                inside,
                self._timeframe,
                now_ns=now_ns,
                session_of=self._session_of,
                revision_of=_constant(revision),
                settle_after_seconds=self._settle_after,
                revised_starts=frozenset({start}) if start in self._settled else frozenset(),
            )
            if previous is not None and _same_values(previous, bar):
                continue
            self._revision[start] = revision
            self._emitted[start] = bar
            changed.append(bar)
        return changed

    def settle(self, now_ns: int) -> list[MarketBar]:
        """Mark buckets past their settle window SETTLED_BY_POLICY (no revision bump)."""

        updated: list[MarketBar] = []
        for start, bar in sorted(self._emitted.items()):
            if start in self._settled:
                continue
            state = settlement_state(
                bar.bar_end_ns, now_ns, settle_after_seconds=self._settle_after
            )
            if state is BarSettlementState.SETTLED_BY_POLICY:
                self._settled.add(start)
                settled = _with_state(bar, state)
                self._emitted[start] = settled
                updated.append(settled)
        return updated

    def current(self) -> Sequence[MarketBar]:
        return [self._emitted[s] for s in sorted(self._emitted)]

    def _prune(self) -> None:
        """Forget events of settled buckets beyond the retention window. A correction that
        arrives even later than that can no longer rebuild its bar (documented limit)."""

        if len(self._emitted) <= self._retain:
            return
        cutoff = sorted(self._emitted)[len(self._emitted) - self._retain]
        self._arrival = [
            e
            for e in self._arrival
            if self._bucket(e.event_time_ns) >= cutoff
            or self._bucket(e.event_time_ns) not in self._settled
        ]


def _constant(value: int) -> Callable[[int], int]:
    return lambda _start: value


def _same_values(a: MarketBar, b: MarketBar) -> bool:
    return (a.open, a.high, a.low, a.close, a.volume, a.trade_count) == (
        b.open,
        b.high,
        b.low,
        b.close,
        b.volume,
        b.trade_count,
    )


def _with_state(bar: MarketBar, state: BarSettlementState) -> MarketBar:
    return replace(bar, settlement_state=state)
