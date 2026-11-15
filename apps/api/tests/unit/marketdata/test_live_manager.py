"""Live manager against the scripted fake WebSocket (M4.18, M4.137-M4.140, M4.142)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from tests.fakes.fake_market_ws import (
    ConnectionScript,
    Drop,
    EndStream,
    FakeMarketWS,
    Silence,
    StopManager,
    alpaca_batch,
    auth_failure,
    correction,
    duplicate,
    fixture,
    flood,
    late_bar,
    match,
    normal,
    out_of_order,
    rate_limited,
    sequence_gap,
)
from trading_platform.marketdata.enums import GapReason, TradeStatus
from trading_platform.marketdata.freshness import ConnectionState
from trading_platform.marketdata.live_manager import GapNotice, LiveManager
from trading_platform.marketdata.providers.contracts import ProviderEvent
from trading_platform.marketdata.providers.messages import AlpacaNormalizer, CoinbaseNormalizer
from trading_platform.marketdata.ratelimit import RateLimitBudget
from trading_platform.marketdata.subscriptions import StreamPriority, SubscriptionBudget

BTC, AAPL = uuid.UUID(int=77), uuid.UUID(int=1)
CS = ConnectionState


class RecordingSink:
    def __init__(self) -> None:
        self.events: list[ProviderEvent] = []
        self.gaps: list[GapNotice] = []
        self.states: list[ConnectionState] = []

    def on_events(self, events: list[ProviderEvent]) -> None:
        self.events.extend(events)

    def on_gap(self, gap: GapNotice) -> None:
        self.gaps.append(gap)

    def on_state(self, state: ConnectionState) -> None:
        self.states.append(state)


class Ticker:
    """A strictly increasing fake clock (10 ms per reading)."""

    def __init__(self) -> None:
        self.now = 1_800_000_000 * 10**9

    def __call__(self) -> int:
        self.now += 10_000_000
        return self.now


class Sleeps:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


def build(
    scripts: list[ConnectionScript],
    *,
    provider: str = "coinbase",
    symbols: tuple[str, ...] = ("BTC-USD",),
    **kw: Any,
):  # type: ignore[no-untyped-def]
    ws = FakeMarketWS(scripts)
    sink, sleeps, clock = RecordingSink(), Sleeps(), Ticker()
    budget = SubscriptionBudget(provider_max=30, app_max=kw.pop("app_max", 28))
    for symbol in symbols:
        budget.want(symbol, StreamPriority.ACTIVE_CHART)
    normalizer: Any = (
        CoinbaseNormalizer(lambda p: BTC if p == "BTC-USD" else None, clock_ns=clock)
        if provider == "coinbase"
        else AlpacaNormalizer(lambda s: AAPL if s == "AAPL" else None, clock_ns=clock)
    )
    manager = LiveManager(
        transport_factory=ws.factory,
        normalizer=normalizer,
        budget=budget,
        sink=sink,
        clock_ns=clock,
        sleep=sleeps,
        rng=lambda: 1.0,  # the backoff ceiling, so delays are predictable
        **kw,
    )
    ws.stop = manager.stop
    return manager, ws, sink, sleeps


async def test_normal_flow_connects_subscribes_and_delivers_events() -> None:
    manager, ws, sink, _ = build([ConnectionScript(normal(3) + [StopManager()])])
    await manager.run()
    assert ws.log == ["connect", "subscribe:BTC-USD", "close"]
    assert [s for s in sink.states][:2] == [CS.CONNECTING, CS.CONNECTED]
    assert len(sink.events) == 3 and all(e.trade for e in sink.events)
    assert manager.status.messages == 3 and manager.status.sequence_gaps == 0
    assert manager.status.state is CS.DISCONNECTED and sink.gaps == []


async def test_a_disconnect_reconnects_resubscribes_and_reports_the_gap() -> None:
    scripts = [
        ConnectionScript(normal(2) + [Drop()]),
        ConnectionScript([match(500), StopManager()]),  # a NEW sequence context after reconnect
    ]
    manager, ws, sink, sleeps = build(scripts)
    await manager.run()
    assert ws.log == [
        "connect",
        "subscribe:BTC-USD",
        "close",
        "connect",
        "subscribe:BTC-USD",
        "close",
    ]
    assert CS.RECONNECTING in sink.states and manager.status.reconnects == 1
    (gap,) = sink.gaps
    assert gap.reason is GapReason.WS_DISCONNECT and gap.end_ns is not None
    assert gap.start_ns < gap.end_ns  # starts at the last message we saw
    assert sleeps.delays == [1.0]  # first backoff step (jitter pinned to the ceiling)
    assert manager.status.sequence_gaps == 0  # reconnect reset the sequence context, not a "gap"
    assert len(sink.events) == 3


async def test_backoff_grows_and_the_manager_gives_up_after_its_attempts() -> None:
    scripts = [ConnectionScript([Drop()]) for _ in range(4)]
    manager, ws, sink, sleeps = build(scripts, max_reconnect_attempts=3)
    await manager.run()
    assert sleeps.delays == [1.0, 2.0, 4.0]
    assert manager.status.state is CS.DISCONNECTED and len(ws.transports) == 4
    assert len(sink.gaps) == 0  # never came back, so the gap is still open (not falsely closed)


async def test_a_silent_link_is_declared_stale_and_reconnected() -> None:
    scripts = [
        ConnectionScript(normal(1) + [Silence()]),
        ConnectionScript([match(900), StopManager()]),
    ]
    manager, ws, sink, _ = build(scripts, stale_after_seconds=0.05)
    await manager.run()
    assert manager.status.reconnects == 1 and "connect" in ws.log
    assert manager.status.last_error is not None and len(sink.gaps) == 1


async def test_a_clean_end_of_stream_is_treated_as_a_drop() -> None:
    scripts = [
        ConnectionScript(normal(1) + [EndStream()]),
        ConnectionScript([match(700), StopManager()]),
    ]
    manager, _, sink, _ = build(scripts)
    await manager.run()
    assert manager.status.reconnects == 1 and len(sink.gaps) == 1


async def test_a_sequence_gap_is_reported_open_and_the_stream_continues() -> None:
    manager, _, sink, _ = build([ConnectionScript(sequence_gap() + [StopManager()])])
    await manager.run()
    (gap,) = sink.gaps
    assert gap.reason is GapReason.SEQUENCE_GAP and gap.end_ns is None  # open until REST repair
    assert "102-104" in gap.detail and manager.status.sequence_gaps == 1
    assert len(sink.events) == 3  # 105 was still applied


async def test_duplicates_and_out_of_order_messages_corrupt_nothing() -> None:
    dup, _, dup_sink, _ = build([ConnectionScript(duplicate() + [StopManager()])])
    await dup.run()
    assert len(dup_sink.events) == 2 and dup.status.duplicates_or_out_of_order == 1

    late, _, late_sink, _ = build([ConnectionScript(out_of_order() + [StopManager()])])
    await late.run()
    sequences = [e.trade.provider_sequence for e in late_sink.events if e.trade]
    assert sequences == [100, 101, 105, 106]  # 104 after 105 was not applied
    assert late.status.duplicates_or_out_of_order == 1 and late.status.sequence_gaps == 1


async def test_a_schema_broken_message_is_quarantined_and_the_stream_survives() -> None:
    broken = {k: v for k, v in match(101).items() if k != "price"}
    manager, _, sink, _ = build([ConnectionScript([match(100), broken, match(101), StopManager()])])
    await manager.run()
    assert manager.status.quarantined == 1 and len(sink.events) == 2
    assert manager.status.last_error is not None and "price" in manager.status.last_error


async def test_unmapped_products_and_heartbeats_do_not_reach_the_sink() -> None:
    other = dict(match(101), product_id="DOGE-USD")
    heartbeat = dict(fixture("coinbase", "heartbeat"), sequence=102)
    manager, _, sink, _ = build([ConnectionScript([match(100), other, heartbeat, StopManager()])])
    await manager.run()
    assert len(sink.events) == 1 and manager.status.skipped == 1


async def test_auth_failure_stops_without_retrying() -> None:
    manager, ws, sink, sleeps = build([auth_failure(), ConnectionScript([])])
    await manager.run()
    assert (
        manager.status.state is CS.AUTH_FAILED and len(ws.transports) == 1 and sleeps.delays == []
    )
    assert CS.AUTH_FAILED in sink.states


async def test_a_429_waits_for_retry_after_and_penalizes_the_shared_budget() -> None:
    budget_time = {"now": 0.0}
    limiter = RateLimitBudget(10, clock=lambda: budget_time["now"])
    scripts = [rate_limited(7), ConnectionScript(normal(1) + [StopManager()])]
    manager, _, sink, sleeps = build(scripts, rate_limit=limiter)
    await manager.run()
    assert CS.RATE_LIMITED in sink.states and 7 in sleeps.delays
    assert limiter._blocked_until == 7.0  # everyone else backs off too
    assert len(sink.events) == 1


async def test_late_bar_and_correction_scenarios_flow_through_the_alpaca_normalizer() -> None:
    manager, _, sink, _ = build(
        [ConnectionScript(late_bar() + [StopManager()])], provider="alpaca", symbols=("AAPL",)
    )
    await manager.run()
    first, second = (e.bar for e in sink.events)
    assert first and second and first.logical_key == second.logical_key
    assert (first.revision, second.revision) == (1, 2)

    manager, _, sink, _ = build(
        [ConnectionScript(correction() + [StopManager()])], provider="alpaca", symbols=("AAPL",)
    )
    await manager.run()
    trade, fix = (e.trade for e in sink.events)
    assert trade and fix and fix.status is TradeStatus.CORRECTED
    assert fix.correction_of_provider_trade_id == trade.provider_trade_id


async def test_alpaca_array_messages_are_unpacked() -> None:
    manager, _, sink, _ = build(
        [ConnectionScript(alpaca_batch() + [StopManager()])], provider="alpaca", symbols=("AAPL",)
    )
    await manager.run()
    assert [bool(e.trade) for e in sink.events] == [True, False] and sink.events[
        1
    ].quote is not None


async def test_a_flood_is_handled_message_by_message_without_loss() -> None:
    manager, _, sink, _ = build([ConnectionScript(flood(500) + [StopManager()])])
    await manager.run()
    assert len(sink.events) == 500 and manager.status.messages == 500
    assert manager.status.sequence_gaps == 0


async def test_forty_requested_symbols_never_exceed_the_app_cap_and_the_chart_is_kept() -> None:
    background = tuple(f"S{i:02d}" for i in range(39))
    manager, ws, _, _ = build([ConnectionScript([StopManager()])], symbols=(), app_max=28)
    for symbol in background:
        manager._budget.want(symbol, StreamPriority.BACKGROUND_WATCHLIST)
    manager._budget.want("CHART", StreamPriority.ACTIVE_CHART)  # asked for LAST, still kept
    await manager.run()
    subscribed = ws.transports[0].subscribed
    assert len(subscribed) == 28 and "CHART" in subscribed  # provider receives <= app cap
    plan = manager._budget.plan()
    assert len(plan.snapshot_only) == 12  # overflow is explicit, not silently dropped


async def test_a_live_subscription_change_sends_only_the_difference() -> None:
    manager, ws, _, _ = build([ConnectionScript(normal(3) + [StopManager()])], app_max=2)
    manager._budget.want("ETH-USD", StreamPriority.VISIBLE_WATCHLIST)
    await manager.run()  # subscribes BTC-USD + ETH-USD, then stops
    assert ws.transports[0].subscribed == {"BTC-USD", "ETH-USD"}

    live, ws2, _, _ = build([ConnectionScript(normal(1) + [StopManager()])], app_max=2)
    live._budget.want("ETH-USD", StreamPriority.VISIBLE_WATCHLIST)
    # apply a plan only while CONNECTED: before connecting it is a no-op (the connect will do it)
    await live.apply_plan(live._budget.plan())
    assert ws2.log == []
    await live.run()
    assert ws2.log.count("connect") == 1


@pytest.mark.parametrize("state", [CS.CONNECTING, CS.CONNECTED, CS.DISCONNECTED])
async def test_state_changes_are_reported_once_each(state: ConnectionState) -> None:
    manager, _, sink, _ = build([ConnectionScript(normal(1) + [StopManager()])])
    await manager.run()
    assert sink.states.count(state) == 1


async def test_stop_interrupts_a_silent_stream_immediately() -> None:
    import asyncio

    manager, _, sink, _ = build([ConnectionScript(normal(1) + [Silence()])], stale_after_seconds=30)
    task = asyncio.create_task(manager.run())
    for _ in range(50):
        await asyncio.sleep(0.01)
        if CS.CONNECTED in sink.states:
            break
    manager.stop()  # must not wait for the 30 s liveness window
    await asyncio.wait_for(task, timeout=2)
    assert manager.status.state is CS.DISCONNECTED
