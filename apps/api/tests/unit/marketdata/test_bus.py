"""Browser fan-out bus: subscribe/ack, refcounts, envelopes, coalescing, slow clients
(M4.66-M4.72, M4.130-M4.131)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest

from tests.unit.marketdata.test_canonical_models import INSTRUMENT, MIN, T0, _trade, make_bar
from trading_platform.marketdata.bus import (
    BrowserClient,
    Channel,
    MarketDataBus,
    ProtocolError,
    RejectReason,
    Resolution,
    heartbeat_envelope,
)
from trading_platform.marketdata.enums import MarketDataQuality, TradeStatus
from trading_platform.marketdata.models import MarketQuote
from trading_platform.marketdata.providers.contracts import ProviderEvent

AAPL, MSFT, DEAD = INSTRUMENT, uuid.UUID(int=2), uuid.UUID(int=3)
IEX = Resolution("alpaca", "iex", MarketDataQuality.FREE_EXCHANGE_LIMITED)


class FakeResolver:
    def resolve(self, instrument_id: uuid.UUID, channel: Channel) -> Resolution:
        if instrument_id == DEAD:
            return Resolution(rejected=RejectReason.INSTRUMENT_INACTIVE)
        if instrument_id not in (AAPL, MSFT):
            return Resolution(rejected=RejectReason.NO_PROVIDER_MAPPING)
        if channel is Channel.TRADE and instrument_id == MSFT:
            return Resolution(rejected=RejectReason.SOURCE_BUDGET_EXHAUSTED)
        return IEX


class Listener:
    def __init__(self) -> None:
        self.first: list[tuple[uuid.UUID, Channel]] = []
        self.last: list[tuple[uuid.UUID, Channel]] = []

    def on_first(self, instrument_id: uuid.UUID, channel: Channel) -> None:
        self.first.append((instrument_id, channel))

    def on_last(self, instrument_id: uuid.UUID, channel: Channel) -> None:
        self.last.append((instrument_id, channel))


def request(
    *subs: tuple[uuid.UUID, list[str]], rid: str = "r1", kind: str = "subscribe"
) -> dict[str, Any]:
    return {
        "type": kind,
        "request_id": rid,
        "subscriptions": [{"instrument_id": str(i), "channels": c} for i, c in subs],
    }


def quote(bid: str, event_ns: int = T0, instrument: uuid.UUID = AAPL) -> MarketQuote:
    return MarketQuote(
        instrument_id=instrument,
        provider_id="alpaca",
        feed_id="iex",
        quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
        bid_price=Decimal(bid),
        bid_size=Decimal(1),
        bid_venue=None,
        ask_price=None,
        ask_size=None,
        ask_venue=None,
        conditions=(),
        provider_sequence=None,
        event_time_ns=event_ns,
        received_at_ns=event_ns + 1,
        normalized_at_ns=event_ns + 2,
    )


def bus_with(listener: Listener | None = None) -> tuple[MarketDataBus, Listener]:
    listener = listener or Listener()
    return MarketDataBus(FakeResolver(), listener), listener


# -- subscribe / ack ---------------------------------------------------------------------------
def test_subscribe_returns_an_ack_naming_the_source_the_server_chose() -> None:
    bus, _ = bus_with()
    bus.connect("c1")
    ack = bus.subscribe("c1", request((AAPL, ["bar_1m", "quote"])))
    assert ack == {
        "type": "subscription_ack",
        "request_id": "r1",
        "accepted": [
            {
                "instrument_id": str(AAPL),
                "channels": ["bar_1m", "quote"],
                "provider_id": "alpaca",
                "feed_id": "iex",
                "quality": "FREE_EXCHANGE_LIMITED",
            }
        ],
        "rejected": [],
    }


def test_every_rejection_reason_is_explicit_and_partial_success_is_possible() -> None:
    bus, _ = bus_with()
    bus.connect("c1")
    ack = bus.subscribe(
        "c1",
        request(
            (MSFT, ["quote", "trade"]),
            (DEAD, ["quote"]),
            (uuid.UUID(int=99), ["quote"]),
            (AAPL, ["level2"]),
        ),
    )
    assert [a["channels"] for a in ack["accepted"]] == [["quote"]]  # MSFT quote only
    reasons = {(r["instrument_id"], tuple(r["channels"])): r["reason"] for r in ack["rejected"]}
    assert reasons[(str(MSFT), ("trade",))] == "SOURCE_BUDGET_EXHAUSTED"
    assert reasons[(str(DEAD), ("quote",))] == "INSTRUMENT_INACTIVE"
    assert reasons[(str(uuid.UUID(int=99)), ("quote",))] == "NO_PROVIDER_MAPPING"
    assert reasons[(str(AAPL), ("level2",))] == "UNSUPPORTED_CHANNEL"
    assert set(RejectReason) >= {
        RejectReason.SOURCE_NOT_CONFIGURED,
        RejectReason.AUTH_REQUIRED,
        RejectReason.SOURCE_UNAVAILABLE,
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "nope", "request_id": "r", "subscriptions": []},
        {
            "type": "subscribe",
            "subscriptions": [{"instrument_id": str(AAPL), "channels": ["quote"]}],
        },
        {
            "type": "subscribe",
            "request_id": "",
            "subscriptions": [{"instrument_id": str(AAPL), "channels": ["quote"]}],
        },
        {"type": "subscribe", "request_id": "r", "subscriptions": []},
        {
            "type": "subscribe",
            "request_id": "r",
            "subscriptions": [{"instrument_id": "not-a-uuid", "channels": ["quote"]}],
        },
        {
            "type": "subscribe",
            "request_id": "r",
            "subscriptions": [{"instrument_id": str(AAPL), "channels": []}],
        },
        {
            "type": "subscribe",
            "request_id": "r",
            "subscriptions": [{"instrument_id": str(AAPL), "channels": [1]}],
        },
        # a browser can never name a provider or a URL:
        {
            "type": "subscribe",
            "request_id": "r",
            "subscriptions": [
                {"instrument_id": str(AAPL), "channels": ["quote"], "provider_url": "wss://evil"}
            ],
        },
        {
            "type": "subscribe",
            "request_id": "r",
            "subscriptions": [
                {"instrument_id": str(AAPL), "channels": ["quote"], "provider_id": "yahoo"}
            ],
        },
        {
            "type": "subscribe",
            "request_id": "x" * 65,
            "subscriptions": [{"instrument_id": str(AAPL), "channels": ["quote"]}],
        },
    ],
)
def test_malformed_or_provider_naming_requests_are_refused_and_subscribe_nothing(
    bad: dict[str, Any],
) -> None:
    bus, listener = bus_with()
    bus.connect("c1")
    with pytest.raises(ProtocolError):
        bus.subscribe("c1", bad)
    assert listener.first == [] and bus.refcount(AAPL, Channel.QUOTE) == 0


def test_at_most_100_subscriptions_per_request() -> None:
    bus, _ = bus_with()
    bus.connect("c1")
    many = request(*[(uuid.uuid4(), ["quote"]) for _ in range(101)])
    with pytest.raises(ProtocolError, match="at most 100"):
        bus.subscribe("c1", many)


# -- reference counts --------------------------------------------------------------------------
def test_two_clients_wanting_the_same_quote_cost_one_provider_subscription() -> None:
    bus, listener = bus_with()
    bus.connect("chart")
    bus.connect("watchlist")
    bus.subscribe("chart", request((AAPL, ["quote"])))
    bus.subscribe("watchlist", request((AAPL, ["quote"])))
    assert bus.refcount(AAPL, Channel.QUOTE) == 2
    assert listener.first == [(AAPL, Channel.QUOTE)]  # the provider subscription starts once
    bus.disconnect("chart")
    assert listener.last == [] and bus.refcount(AAPL, Channel.QUOTE) == 1
    bus.unsubscribe("watchlist", request((AAPL, ["quote"]), kind="unsubscribe"))
    assert listener.last == [(AAPL, Channel.QUOTE)] and bus.refcount(AAPL, Channel.QUOTE) == 0


def test_resubscribing_twice_does_not_double_count_and_disconnect_releases_everything() -> None:
    bus, listener = bus_with()
    bus.connect("c1")
    bus.subscribe("c1", request((AAPL, ["quote", "bar_1m"])))
    bus.subscribe("c1", request((AAPL, ["quote"]), rid="r2"))
    assert bus.refcount(AAPL, Channel.QUOTE) == 1
    bus.disconnect("c1")
    assert bus.client_count == 0 and set(listener.last) == {
        (AAPL, Channel.QUOTE),
        (AAPL, Channel.BAR_1M),
    }
    bus.disconnect("c1")  # a second disconnect is harmless


def test_unsubscribing_something_never_subscribed_is_a_quiet_no_op() -> None:
    bus, listener = bus_with()
    bus.connect("c1")
    ack = bus.unsubscribe("c1", request((AAPL, ["quote", "bogus"]), kind="unsubscribe"))
    assert ack["removed"] == [] and listener.last == []


# -- publishing --------------------------------------------------------------------------------
def test_events_go_only_to_clients_subscribed_to_that_instrument_and_channel() -> None:
    bus, _ = bus_with()
    a, b = bus.connect("a"), bus.connect("b")
    bus.subscribe("a", request((AAPL, ["quote"])))
    bus.subscribe("b", request((AAPL, ["trade"]), (MSFT, ["quote"])))
    delivered = bus.publish([ProviderEvent(quote=quote("10")), ProviderEvent(trade=_trade())])
    assert delivered == 2
    assert [e["type"] for e in a.drain()] == ["quote"] and [e["type"] for e in b.drain()] == [
        "trade"
    ]
    assert bus.publish([ProviderEvent(control="heartbeat")]) == 0  # controls are not fan-out data


def test_envelopes_carry_source_quality_string_timestamps_and_null_for_missing() -> None:
    bus, _ = bus_with()
    client = bus.connect("c")
    bus.subscribe("c", request((AAPL, ["quote", "trade", "bar_1m"])))
    bus.publish(
        [
            ProviderEvent(quote=quote("187.25", event_ns=1_700_000_040_123_456_789)),
            ProviderEvent(
                trade=replace(
                    _trade(), price=Decimal("187.250"), size=Decimal("0"), event_time_ns=T0
                )
            ),
            ProviderEvent(bar=make_bar(T0)),
        ]
    )
    q, t, b = client.drain()
    assert q["event_time_ns"] == "1700000040123456789" and isinstance(q["event_time_ns"], str)
    assert (q["provider_id"], q["feed_id"], q["quality"]) == (
        "alpaca",
        "iex",
        "FREE_EXCHANGE_LIMITED",
    )
    assert (
        q["payload"]["ask_price"] is None and q["payload"]["bid_price"] == "187.25"
    )  # null, not 0
    assert t["payload"]["size"] == "0" and t["payload"]["price"] == "187.250"  # zero stays zero
    assert t["payload"]["status"] == TradeStatus.ACTIVE.value
    assert b["type"] == "bar" and b["payload"]["revision"] == 1 and b["payload"]["open"] == "10"
    assert b["payload"]["settlement_state"] == "SETTLED_BY_POLICY"
    # the chart filters live bars by session exactly as the REST answer does
    assert b["payload"]["session_kind"] == make_bar(T0).session_kind.value


def test_only_one_minute_bars_use_the_bar_1m_channel() -> None:
    bus, _ = bus_with()
    client = bus.connect("c")
    bus.subscribe("c", request((AAPL, ["bar_1m"])))
    five = make_bar(T0, timeframe_seconds=300, bar_end_ns=T0 + 5 * MIN)
    assert bus.publish([ProviderEvent(bar=five)]) == 0 and len(client) == 0


def test_heartbeat_is_the_servers_own_and_carries_its_time() -> None:
    assert heartbeat_envelope(123) == {"type": "heartbeat", "server_time_ns": "123"}


# -- slow consumers ----------------------------------------------------------------------------
def test_superseded_quotes_and_bar_revisions_coalesce_to_the_newest() -> None:
    bus, _ = bus_with()
    client = bus.connect("c")
    bus.subscribe("c", request((AAPL, ["quote", "bar_1m"])))
    bus.publish([ProviderEvent(quote=quote(str(v), event_ns=T0 + v)) for v in range(1, 6)])
    for revision in (1, 2, 3):
        bus.publish(
            [
                ProviderEvent(
                    bar=replace(
                        make_bar(T0),
                        revision=revision,
                        high=Decimal(20),
                        close=Decimal(10 + revision),
                    )
                )
            ]
        )
    out = client.drain()
    assert [e["type"] for e in out] == ["quote", "bar"]  # one of each, not eight messages
    assert out[0]["payload"]["bid_price"] == "5" and out[1]["payload"]["revision"] == 3
    assert client.coalesced == 4 + 2


def test_a_different_bar_minute_is_not_coalesced_away() -> None:
    bus, _ = bus_with()
    client = bus.connect("c")
    bus.subscribe("c", request((AAPL, ["bar_1m"])))
    bus.publish([ProviderEvent(bar=make_bar(T0)), ProviderEvent(bar=make_bar(T0 + MIN))])
    assert len(client.drain()) == 2


def test_trades_are_never_merged_and_a_full_outbox_evicts_presentation_state_first() -> None:
    bus, _ = bus_with()
    client = bus.connect("c", max_queue=3)
    bus.subscribe("c", request((AAPL, ["quote", "trade"])))
    bus.publish([ProviderEvent(quote=quote("1"))])
    for i in range(4):
        bus.publish(
            [
                ProviderEvent(
                    trade=replace(_trade(), provider_trade_id=f"t{i}", event_time_ns=T0 + i)
                )
            ]
        )
    kinds = [e["type"] for e in client.drain()]
    assert (
        kinds == ["trade", "trade", "trade"] and client.dropped == 1
    )  # the quote went first, then a trade


def test_a_client_that_keeps_losing_trades_is_flagged_to_reconnect_and_others_are_unaffected() -> (
    None
):
    bus, _ = bus_with()
    slow = bus.connect("slow", max_queue=2, max_dropped=5)
    fast = bus.connect("fast")
    bus.subscribe("slow", request((AAPL, ["trade"])))
    bus.subscribe("fast", request((AAPL, ["trade"])))
    for i in range(20):  # the provider read loop just publishes: it never waits on `slow`
        bus.publish(
            [
                ProviderEvent(
                    trade=replace(_trade(), provider_trade_id=f"t{i}", event_time_ns=T0 + i)
                )
            ]
        )
    assert bus.lagging_clients() == ["slow"] and slow.disconnect_requested
    assert len(fast) == 20 and fast.dropped == 0  # a healthy client lost nothing


def test_drain_respects_a_limit_and_preserves_order() -> None:
    client = BrowserClient("c")
    for i in range(5):
        client.push({"n": i}, None)
    assert [e["n"] for e in client.drain(2)] == [0, 1] and len(client) == 3
    assert [e["n"] for e in client.drain()] == [2, 3, 4] and client.drain() == []


def test_a_late_listener_hears_existing_demand_and_the_source_is_readable():
    bus = MarketDataBus(FakeResolver())
    bus.connect("a")
    bus.subscribe("a", request((AAPL, ["quote"]), (AAPL, ["trade"])))
    assert bus.source_of(AAPL, Channel.QUOTE) == IEX and bus.source_of(MSFT, Channel.QUOTE) is None
    late = Listener()
    bus.set_listener(late)  # the live runtime is built after the bus, so it must catch up
    assert sorted(late.first, key=lambda key: key[1].value) == [
        (AAPL, Channel.QUOTE),
        (AAPL, Channel.TRADE),
    ]
    bus.disconnect("a")
    assert sorted(late.last, key=lambda key: key[1].value) == sorted(
        late.first, key=lambda k: k[1].value
    )
    assert bus.source_of(AAPL, Channel.QUOTE) is None  # forgotten once the last subscriber is gone
