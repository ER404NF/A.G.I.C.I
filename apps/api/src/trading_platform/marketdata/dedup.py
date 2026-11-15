"""Deduplication, corrections and bar revisions (M4.12, M4.14, M4.89, M4.90).

Retry-safe by construction: feeding the same events (or an equivalent backfill) through these
functions twice yields the same result, so a retried pipeline can never create duplicate
canonical rows.

* trades: keyed by ``(provider, feed, instrument, provider_trade_id)`` when the provider gives
  an id, otherwise by a stable hash of the identifying fields (never of the receive time);
* a CANCELED/ERROR event removes the trade it names; a CORRECTED trade replaces the one it
  corrects; both report the event times they touched so locally derived bars can be rebuilt;
* bars: one logical bar (key + revision); the highest revision wins and a lower one arriving
  late is ignored, so out-of-order delivery cannot roll a bar back.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from uuid import UUID

from trading_platform.marketdata.enums import TradeStatus
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar, MarketTrade

_REMOVING = (TradeStatus.CANCELED, TradeStatus.ERROR)


def trade_dedup_key(trade: MarketTrade) -> tuple[object, ...]:
    if trade.provider_trade_id:
        return (
            "id",
            trade.provider_id,
            trade.feed_id,
            trade.instrument_id,
            trade.provider_trade_id,
        )
    identity = "|".join(
        (
            trade.provider_id,
            trade.feed_id,
            str(trade.instrument_id),
            str(trade.event_time_ns),
            format(trade.price.normalize(), "f"),
            format(trade.size.normalize(), "f"),
            trade.venue_code or "",
            ",".join(trade.conditions),
        )
    )
    return ("hash", hashlib.sha256(identity.encode()).hexdigest())


@dataclass
class ResolvedTrades:
    trades: list[MarketTrade] = field(default_factory=list)  # effective, ordered by event time
    duplicates: int = 0
    affected_event_ns: set[int] = field(default_factory=set)  # bars covering these need a rebuild


def resolve_trades(events: Iterable[MarketTrade]) -> ResolvedTrades:
    """Collapse a stream of trade events into the effective set of trades."""

    result = ResolvedTrades()
    by_key: dict[tuple[object, ...], MarketTrade] = {}
    order: list[tuple[object, ...]] = []

    def find_original(trade: MarketTrade, original_id: str) -> tuple[object, ...]:
        return ("id", trade.provider_id, trade.feed_id, trade.instrument_id, original_id)

    for event in events:
        target_id = event.correction_of_provider_trade_id or (
            event.provider_trade_id if event.status in _REMOVING else None
        )
        if event.status in _REMOVING and target_id:
            key = find_original(event, target_id)
            removed = by_key.pop(key, None)
            if removed is not None:
                order.remove(key)
                result.affected_event_ns.add(removed.event_time_ns)
            result.affected_event_ns.add(event.event_time_ns)
            continue

        if event.status is TradeStatus.CORRECTED and event.correction_of_provider_trade_id:
            key = find_original(event, event.correction_of_provider_trade_id)
            original = by_key.pop(key, None)
            if original is not None:
                order.remove(key)
                result.affected_event_ns.add(original.event_time_ns)
            result.affected_event_ns.add(event.event_time_ns)

        key = trade_dedup_key(event)
        if key in by_key:
            result.duplicates += 1
            continue
        by_key[key] = event
        order.append(key)

    result.trades = sorted((by_key[k] for k in order), key=lambda t: t.event_time_ns)
    return result


def affected_bucket_starts(event_ns: Iterable[int], timeframe_seconds: int) -> list[int]:
    span = timeframe_seconds * NS_PER_SECOND
    return sorted({t - (t % span) for t in event_ns})


def latest_bar_revisions(
    bars: Iterable[MarketBar],
) -> dict[tuple[UUID, str, str, int, int, object], MarketBar]:
    """One bar per logical key: the highest revision, ties broken by the later observation."""

    latest: dict[tuple[UUID, str, str, int, int, object], MarketBar] = {}
    for bar in bars:
        current = latest.get(bar.logical_key)
        if current is None or (bar.revision, bar.last_observed_at_ns) > (
            current.revision,
            current.last_observed_at_ns,
        ):
            latest[bar.logical_key] = bar
    return latest
