"""Alpaca IEX WebSocket stream primitives (M0.7.9, M0.7.11).

The live socket I/O loop (actually opening ``wss://stream.data.alpaca.markets/v2/iex``
and reading frames) is deliberately not implemented here yet: this
environment has no Alpaca credentials to test a live connection against,
and M0.44 requires unit tests against fixtures with integration tests
skipped when credentials are absent. What M0.7.11 actually requires —
reconnect-with-backoff, resubscribe-after-reconnect, event dedup, and
stale-feed detection — is implemented below as pure, unit-testable state
machines, ready to be driven by a real socket loop once M1's async runtime
exists.

Required behavior (M0.7.11):
- reconnect WebSocket with exponential backoff;
- resubscribe symbols after reconnect;
- deduplicate events;
- detect stale feed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from trading_platform.data_sources.retry import next_retry_delay

WS_URL = "wss://stream.data.alpaca.markets/v2/iex"
SANDBOX_WS_URL = "wss://stream.data.sandbox.alpaca.markets/v2/iex"

#: Same M0.39 backoff schedule as HTTP retries, reused for WebSocket reconnects
#: (extracted to `trading_platform.data_sources.retry` once a second consumer needed it).
next_reconnect_delay = next_retry_delay


def build_subscribe_message(
    *,
    trades: list[str] | None = None,
    quotes: list[str] | None = None,
    bars: list[str] | None = None,
) -> dict:
    """M0.7.9 subscribe message. Only non-empty channels are included."""
    message: dict[str, object] = {"action": "subscribe"}
    if trades:
        message["trades"] = list(trades)
    if quotes:
        message["quotes"] = list(quotes)
    if bars:
        message["bars"] = list(bars)
    return message


@dataclass
class SubscriptionState:
    """Tracks desired subscriptions so they can be replayed after a reconnect."""

    trades: set[str] = field(default_factory=set)
    quotes: set[str] = field(default_factory=set)
    bars: set[str] = field(default_factory=set)

    def subscribe(
        self,
        *,
        trades: list[str] | None = None,
        quotes: list[str] | None = None,
        bars: list[str] | None = None,
    ) -> None:
        self.trades.update(trades or [])
        self.quotes.update(quotes or [])
        self.bars.update(bars or [])

    def unsubscribe(
        self,
        *,
        trades: list[str] | None = None,
        quotes: list[str] | None = None,
        bars: list[str] | None = None,
    ) -> None:
        self.trades.difference_update(trades or [])
        self.quotes.difference_update(quotes or [])
        self.bars.difference_update(bars or [])

    def resubscribe_message(self) -> dict:
        """The message to send immediately after a reconnect."""
        return build_subscribe_message(
            trades=sorted(self.trades),
            quotes=sorted(self.quotes),
            bars=sorted(self.bars),
        )


class EventDeduplicator:
    """Bounded-memory dedup for stream events (M0.7.11: deduplicate events).

    Alpaca does not guarantee exactly-once delivery across a reconnect,
    so events are deduped by ``(channel, symbol, timestamp)``.
    """

    def __init__(self, *, max_seen: int = 10_000) -> None:
        self._max_seen = max_seen
        self._seen: dict[tuple, None] = {}

    def is_duplicate(self, channel: str, symbol: str, timestamp: str) -> bool:
        key = (channel, symbol, timestamp)
        if key in self._seen:
            return True
        self._seen[key] = None
        if len(self._seen) > self._max_seen:
            oldest = next(iter(self._seen))
            del self._seen[oldest]
        return False


def is_feed_stale(
    *,
    last_message_at: float | None,
    now: float,
    threshold_seconds: float,
) -> bool:
    """M0.7.11: detect a stale feed (no messages for longer than the threshold)."""
    if last_message_at is None:
        return False
    return (now - last_message_at) > threshold_seconds
