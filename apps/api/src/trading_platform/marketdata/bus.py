"""Browser fan-out for live market data (M4.66-M4.72, M4.130-M4.131).

This is the PRESENTATION side of the live bus: it takes normalized provider events and delivers
them to browser clients. It is deliberately synchronous and non-blocking so a slow browser can
never stall the provider read loop:

* every client has a small bounded outbox; ``publish`` only appends to it;
* superseded quotes and superseded live-bar revisions COALESCE to the newest state (the outbox
  keeps one entry per key), trades are never merged;
* when an outbox is full the coalescible entries are evicted first, then the oldest trade, and a
  client that keeps losing data past a limit is flagged for disconnection (a browser that has
  irrecoverably lagged reconnects and asks for the latest canonical state instead);
* canonical storage never goes through this path, so a lagging browser cannot lose canonical data.

Subscriptions are reference counted per ``(instrument, channel)`` across ALL clients: two
components (chart and watchlist) wanting the same quote cost one provider subscription. Whether a
subscription is allowed, and from which provider/feed, is decided by an injected resolver: a
browser can never name a provider or URL (M4.69).

Wire format notes: nanosecond timestamps are decimal STRINGS (they exceed 2^53), prices/sizes are
decimal strings, and a missing value is ``null``.
"""

from __future__ import annotations

import itertools
import logging
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from trading_platform.marketdata.enums import MarketDataQuality
from trading_platform.marketdata.models import MarketBar, MarketQuote, MarketTrade
from trading_platform.marketdata.providers.contracts import ProviderEvent

MAX_SUBSCRIPTIONS_PER_REQUEST = 100
MAX_REQUEST_ID = 64

logger = logging.getLogger(__name__)


class Channel(StrEnum):
    BAR_1M = "bar_1m"
    QUOTE = "quote"
    TRADE = "trade"


class RejectReason(StrEnum):
    NO_PROVIDER_MAPPING = "NO_PROVIDER_MAPPING"
    SOURCE_NOT_CONFIGURED = "SOURCE_NOT_CONFIGURED"
    SOURCE_BUDGET_EXHAUSTED = "SOURCE_BUDGET_EXHAUSTED"
    UNSUPPORTED_CHANNEL = "UNSUPPORTED_CHANNEL"
    INSTRUMENT_INACTIVE = "INSTRUMENT_INACTIVE"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"


class ProtocolError(ValueError):
    """The client message is malformed; the client gets an error, nothing is subscribed."""


@dataclass(frozen=True)
class Resolution:
    """The server-side answer for one (instrument, channel)."""

    provider_id: str | None = None
    feed_id: str | None = None
    quality: MarketDataQuality | None = None
    rejected: RejectReason | None = None


class SubscriptionResolver(Protocol):
    def resolve(self, instrument_id: uuid.UUID, channel: Channel) -> Resolution: ...


class SubscriptionListener(Protocol):
    """Told when the FIRST client wants a stream and when the LAST one lets go, so the provider
    subscription (and its budget) follows real demand."""

    def on_first(self, instrument_id: uuid.UUID, channel: Channel) -> None: ...

    def on_last(self, instrument_id: uuid.UUID, channel: Channel) -> None: ...


class _NoListener:
    def on_first(self, instrument_id: uuid.UUID, channel: Channel) -> None:
        return None

    def on_last(self, instrument_id: uuid.UUID, channel: Channel) -> None:
        return None


# -- envelopes --------------------------------------------------------------------------------
def _s(value: object) -> str | None:
    return (
        None if value is None else format(value, "f") if hasattr(value, "is_finite") else str(value)
    )


def bar_envelope(bar: MarketBar) -> dict[str, Any]:
    return {
        "type": "bar",
        "instrument_id": str(bar.instrument_id),
        "provider_id": bar.provider_id,
        "feed_id": bar.feed_id,
        "quality": bar.quality.value,
        "event_time_ns": str(bar.bar_start_ns),
        "payload": {
            "timeframe_seconds": bar.timeframe_seconds,
            "bar_start_ns": str(bar.bar_start_ns),
            "open": _s(bar.open),
            "high": _s(bar.high),
            "low": _s(bar.low),
            "close": _s(bar.close),
            "volume": _s(bar.volume),
            "vwap": _s(bar.vwap),
            "trade_count": bar.trade_count,
            "revision": bar.revision,
            "settlement_state": bar.settlement_state.value,
            # the chart applies the same session filter as the REST answer, so it needs the kind
            "session_kind": bar.session_kind.value,
        },
    }


def quote_envelope(quote: MarketQuote) -> dict[str, Any]:
    return {
        "type": "quote",
        "instrument_id": str(quote.instrument_id),
        "provider_id": quote.provider_id,
        "feed_id": quote.feed_id,
        "quality": quote.quality.value,
        "event_time_ns": str(quote.event_time_ns),
        "payload": {
            "bid_price": _s(quote.bid_price),
            "bid_size": _s(quote.bid_size),
            "ask_price": _s(quote.ask_price),
            "ask_size": _s(quote.ask_size),
            "received_at_ns": str(quote.received_at_ns),
        },
    }


def trade_envelope(trade: MarketTrade) -> dict[str, Any]:
    return {
        "type": "trade",
        "instrument_id": str(trade.instrument_id),
        "provider_id": trade.provider_id,
        "feed_id": trade.feed_id,
        "quality": trade.quality.value,
        "event_time_ns": str(trade.event_time_ns),
        "payload": {
            "price": _s(trade.price),
            "size": _s(trade.size),
            "status": trade.status.value,
            "provider_trade_id": trade.provider_trade_id,
            "received_at_ns": str(trade.received_at_ns),
        },
    }


def heartbeat_envelope(now_ns: int) -> dict[str, Any]:
    """OUR heartbeat (distinct from the provider's): tells the browser the server is alive."""

    return {"type": "heartbeat", "server_time_ns": str(now_ns)}


def _channel_and_envelope(
    event: ProviderEvent,
) -> tuple[uuid.UUID, Channel, dict[str, Any], tuple[Any, ...] | None] | None:
    """(instrument, channel, envelope, coalesce key or None)."""

    if event.quote is not None:
        q = event.quote
        return (
            q.instrument_id,
            Channel.QUOTE,
            quote_envelope(q),
            ("q", q.instrument_id, q.provider_id, q.feed_id),
        )
    if event.bar is not None and event.bar.timeframe_seconds == 60:
        b = event.bar
        return (
            b.instrument_id,
            Channel.BAR_1M,
            bar_envelope(b),
            ("b", b.instrument_id, b.provider_id, b.feed_id, b.bar_start_ns),
        )
    if event.trade is not None:
        t = event.trade
        return t.instrument_id, Channel.TRADE, trade_envelope(t), None
    return None


# -- a browser client -------------------------------------------------------------------------
@dataclass
class BrowserClient:
    client_id: str
    max_queue: int = 1000
    max_dropped: int = 500  # lost trades tolerated before the client is asked to reconnect
    dropped: int = 0
    coalesced: int = 0
    disconnect_requested: bool = False
    _items: OrderedDict[Any, dict[str, Any]] = field(default_factory=OrderedDict)
    _serial: itertools.count = field(default_factory=itertools.count)  # type: ignore[type-arg]
    subscriptions: set[tuple[uuid.UUID, Channel]] = field(default_factory=set)

    def push(self, envelope: dict[str, Any], coalesce_key: tuple[Any, ...] | None) -> None:
        if coalesce_key is not None:
            if coalesce_key in self._items:
                del self._items[coalesce_key]  # the newer state replaces the superseded one
                self.coalesced += 1
            self._items[coalesce_key] = envelope
        else:
            self._items[("t", next(self._serial))] = envelope
        while len(self._items) > self.max_queue:
            self._evict_one()

    def _evict_one(self) -> None:
        """Presentation state (quotes/bars) goes first; only then the oldest trade."""

        for key in self._items:
            if key[0] in ("q", "b"):
                del self._items[key]
                self.coalesced += 1
                return
        self._items.popitem(last=False)
        self.dropped += 1
        if self.dropped > self.max_dropped:
            self.disconnect_requested = True

    def drain(self, limit: int | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while self._items and (limit is None or len(out) < limit):
            out.append(self._items.popitem(last=False)[1])
        return out

    def __len__(self) -> int:
        return len(self._items)


# -- the bus ----------------------------------------------------------------------------------
class MarketDataBus:
    def __init__(
        self, resolver: SubscriptionResolver, listener: SubscriptionListener | None = None
    ) -> None:
        self._resolver = resolver
        self._listener: SubscriptionListener = listener or _NoListener()
        self._clients: dict[str, BrowserClient] = {}
        self._refs: dict[tuple[uuid.UUID, Channel], int] = {}
        self._sources: dict[tuple[uuid.UUID, Channel], Resolution] = {}
        self._bar_observers: list[Callable[[MarketBar], None]] = []

    # -- clients -----------------------------------------------------------------------------
    def connect(
        self, client_id: str, *, max_queue: int = 1000, max_dropped: int = 500
    ) -> BrowserClient:
        client = BrowserClient(client_id, max_queue=max_queue, max_dropped=max_dropped)
        self._clients[client_id] = client
        return client

    def disconnect(self, client_id: str) -> None:
        client = self._clients.pop(client_id, None)
        if client is None:
            return
        for key in list(client.subscriptions):
            self._release(client, key)

    @property
    def client_count(self) -> int:
        return len(self._clients)

    def set_listener(self, listener: SubscriptionListener) -> None:
        """Attach the demand listener after construction (the app builds the bus before the live
        runtime exists). Subscriptions that already exist are announced to it, so a late listener
        never misses demand."""

        self._listener = listener
        for key in list(self._refs):
            listener.on_first(*key)

    def source_of(self, instrument_id: uuid.UUID, channel: Channel) -> Resolution | None:
        """The source the first subscriber was given for this (instrument, channel), if any."""

        return self._sources.get((instrument_id, channel))

    def refcount(self, instrument_id: uuid.UUID, channel: Channel) -> int:
        return self._refs.get((instrument_id, channel), 0)

    # -- subscribe / unsubscribe --------------------------------------------------------------
    def subscribe(
        self,
        client_id: str,
        request: Mapping[str, Any],
        *,
        resolver: SubscriptionResolver | None = None,
    ) -> dict[str, Any]:
        """``resolver`` overrides the bus default for THIS request (the WebSocket handler passes one
        built from a prefetched snapshot of the instruments the request mentions)."""

        client = self._clients[client_id]
        active = resolver or self._resolver
        request_id, entries = self.parse_request(request, "subscribe")
        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        for instrument_id, channel_names in entries:
            ok_channels: list[str] = []
            source: Resolution | None = None
            for name in channel_names:
                try:
                    channel = Channel(name)
                except ValueError:
                    rejected.append(
                        _reject(instrument_id, [name], RejectReason.UNSUPPORTED_CHANNEL)
                    )
                    continue
                resolution = active.resolve(instrument_id, channel)
                if resolution.rejected is not None or resolution.provider_id is None:
                    reason = resolution.rejected or RejectReason.SOURCE_UNAVAILABLE
                    rejected.append(_reject(instrument_id, [channel.value], reason))
                    continue
                key = (instrument_id, channel)
                if key not in client.subscriptions:
                    client.subscriptions.add(key)
                    self._retain(key, resolution)
                ok_channels.append(channel.value)
                source = resolution
            if ok_channels and source is not None:
                accepted.append(
                    {
                        "instrument_id": str(instrument_id),
                        "channels": ok_channels,
                        "provider_id": source.provider_id,
                        "feed_id": source.feed_id,
                        "quality": source.quality.value if source.quality else None,
                    }
                )
        return {
            "type": "subscription_ack",
            "request_id": request_id,
            "accepted": accepted,
            "rejected": rejected,
        }

    def unsubscribe(self, client_id: str, request: Mapping[str, Any]) -> dict[str, Any]:
        client = self._clients[client_id]
        request_id, entries = self.parse_request(request, "unsubscribe")
        removed: list[dict[str, Any]] = []
        for instrument_id, channel_names in entries:
            gone: list[str] = []
            for name in channel_names:
                try:
                    key = (instrument_id, Channel(name))
                except ValueError:
                    continue
                if key in client.subscriptions:
                    self._release(client, key)
                    gone.append(name)
            if gone:
                removed.append({"instrument_id": str(instrument_id), "channels": gone})
        return {"type": "unsubscription_ack", "request_id": request_id, "removed": removed}

    def _retain(self, key: tuple[uuid.UUID, Channel], resolution: Resolution) -> None:
        count = self._refs.get(key, 0)
        self._refs[key] = count + 1
        self._sources[key] = resolution
        if count == 0:
            self._listener.on_first(*key)

    def _release(self, client: BrowserClient, key: tuple[uuid.UUID, Channel]) -> None:
        client.subscriptions.discard(key)
        count = self._refs.get(key, 0) - 1
        if count <= 0:
            self._refs.pop(key, None)
            self._sources.pop(key, None)
            self._listener.on_last(*key)
        else:
            self._refs[key] = count

    @staticmethod
    def parse_request(
        request: Mapping[str, Any], expected_type: str
    ) -> tuple[str, list[tuple[uuid.UUID, list[str]]]]:
        if request.get("type") != expected_type:
            raise ProtocolError(f"expected a {expected_type!r} message")
        request_id = request.get("request_id")
        if not isinstance(request_id, str) or not request_id or len(request_id) > MAX_REQUEST_ID:
            raise ProtocolError("request_id is required (a short string)")
        subscriptions = request.get("subscriptions")
        if not isinstance(subscriptions, list) or not subscriptions:
            raise ProtocolError("subscriptions must be a non-empty list")
        if len(subscriptions) > MAX_SUBSCRIPTIONS_PER_REQUEST:
            raise ProtocolError(
                f"at most {MAX_SUBSCRIPTIONS_PER_REQUEST} subscriptions per request"
            )
        entries: list[tuple[uuid.UUID, list[str]]] = []
        for item in subscriptions:
            if not isinstance(item, Mapping) or set(item) - {"instrument_id", "channels"}:
                # anything else (e.g. a provider name or URL) is refused, not ignored
                raise ProtocolError("a subscription may only contain instrument_id and channels")
            try:
                instrument_id = uuid.UUID(str(item.get("instrument_id")))
            except ValueError as exc:
                raise ProtocolError("instrument_id must be a UUID") from exc
            channels = item.get("channels")
            if (
                not isinstance(channels, list)
                or not channels
                or not all(isinstance(c, str) for c in channels)
            ):
                raise ProtocolError("channels must be a non-empty list of strings")
            entries.append((instrument_id, list(dict.fromkeys(channels))))
        return request_id, entries

    # -- publishing --------------------------------------------------------------------------
    def add_bar_observer(self, observer: Callable[[MarketBar], None]) -> None:
        """Something that must see every published bar once, whoever is subscribed (the live
        indicator hub): it is called for each bar event, and an observer that raises is logged and
        skipped, never allowed to stop delivery to the browsers."""

        self._bar_observers.append(observer)

    def publish(self, events: Sequence[ProviderEvent]) -> int:
        """Deliver events to the clients subscribed to them; returns the number of deliveries.
        NEVER blocks and never raises because of a slow client."""

        delivered = 0
        for event in events:
            if event.bar is not None:
                self._observe_bar(event.bar)
            routed = _channel_and_envelope(event)
            if routed is None:
                continue
            instrument_id, channel, envelope, key = routed
            for client in self._clients.values():
                if (instrument_id, channel) in client.subscriptions:
                    client.push(envelope, key)
                    delivered += 1
        return delivered

    def _observe_bar(self, bar: MarketBar) -> None:
        for observer in self._bar_observers:
            try:
                observer(bar)
            except Exception:  # noqa: BLE001 - an observer must never stop the fan-out
                logger.exception("a bar observer failed")

    def lagging_clients(self) -> list[str]:
        """Clients that should be disconnected (they reconnect and resync from canonical state)."""

        return [c.client_id for c in self._clients.values() if c.disconnect_requested]


def _reject(instrument_id: uuid.UUID, channels: list[str], reason: RejectReason) -> dict[str, Any]:
    return {"instrument_id": str(instrument_id), "channels": channels, "reason": reason.value}


ResolverFn = Callable[[uuid.UUID, Channel], Resolution]
