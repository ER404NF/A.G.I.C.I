"""The always-on live runtime end to end: real PostgreSQL (lease, sessions, writes), the real bus,
manager, sink and service, and the scripted fake provider socket (CLOSEOUT 04-03; M4.66-M4.68).

Nothing here contacts a provider. ``tests/unit/marketdata/test_alpaca_local_server.py`` drives the
Alpaca transport over a real local socket, and the Coinbase proof against the real exchange is a
recorded live run (docs/evidence/M04-gate.md)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.fakes.fake_market_ws import (
    ConnectionScript,
    Drop,
    FakeMarketWS,
    Silence,
    auth_failure,
    match,
)
from tests.integration.conftest import Factory
from trading_platform.core.clock import SystemClock
from trading_platform.core.config import get_settings
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata.bus import Channel, MarketDataBus, RejectReason, Resolution
from trading_platform.marketdata.db_models import LatestMarketTrade, MarketDataGap
from trading_platform.marketdata.enums import MarketDataQuality, SessionKind
from trading_platform.marketdata.gap_scanner import GapRepairScanner
from trading_platform.marketdata.lease import LiveManagerLease
from trading_platform.marketdata.live_runtime import (
    LiveMarketRuntime,
    RuntimeTimings,
    StreamDefinition,
)
from trading_platform.marketdata.live_wiring import coinbase_definition
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.providers.messages import CoinbaseNormalizer

BTC, ETH, GHOST = uuid.UUID(int=77), uuid.UUID(int=78), uuid.UUID(int=999)
FAST = RuntimeTimings(
    flush_interval_seconds=0.02,
    lease_check_seconds=0.05,
    lease_retry_seconds=0.05,
    idle_close_seconds=0.0,
    restart_delay_seconds=0.05,
    tick_seconds=0.02,
    stop_grace_seconds=5.0,
)


class NoSleep:
    async def __call__(self, seconds: float) -> None:
        await asyncio.sleep(0)


class Routes:
    """What the bus's resolver says for each instrument: a provider, or a refusal."""

    def __init__(self, routes: dict[uuid.UUID, str]) -> None:
        self.routes = routes

    def resolve(self, instrument_id: uuid.UUID, channel: Channel) -> Resolution:
        provider = self.routes.get(instrument_id)
        if provider is None:
            return Resolution(rejected=RejectReason.NO_PROVIDER_MAPPING)
        return Resolution(provider, "ws", MarketDataQuality.EXCHANGE_PUBLIC_LIVE)


def request(*subs: tuple[uuid.UUID, list[str]], kind: str = "subscribe") -> dict[str, Any]:
    return {
        "type": kind,
        "request_id": "r",
        "subscriptions": [{"instrument_id": str(i), "channels": c} for i, c in subs],
    }


def eth_match(sequence: int) -> dict[str, Any]:
    return dict(match(sequence), product_id="ETH-USD")


async def eventually(
    check: Callable[[], bool | Awaitable[bool]], *, within: float = 5.0, what: str = ""
) -> None:
    deadline = asyncio.get_running_loop().time() + within
    while True:
        outcome = check()
        if asyncio.iscoroutine(outcome):
            outcome = await outcome
        if outcome:
            return
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"did not happen within {within}s: {what}")
        await asyncio.sleep(0.01)


async def seed(factory: Factory, *symbols: tuple[uuid.UUID, str]) -> None:
    async with factory() as session:
        for instrument_id, symbol in symbols:
            session.add(
                Instrument(
                    instrument_id=instrument_id,
                    instrument_type=InstrumentType.CRYPTO_SPOT_PAIR.value,
                    display_symbol=symbol,
                    display_name=symbol,
                    lifecycle_status=LifecycleStatus.ACTIVE.value,
                    classification_source="t",
                    classification_confidence=Decimal("1"),
                )
            )
        await session.commit()


class Harness:
    """One runtime on its own lease connection, started and stopped around a test."""

    def __init__(
        self,
        factory: Factory,
        tmp_path: Path,
        scripts: list[ConnectionScript],
        *,
        routes: dict[uuid.UUID, str] | None = None,
        app_max: int = 28,
        lease_name: str | None = None,
        unconfigured: dict[str, str] | None = None,
        options: dict[str, Any] | None = None,
        extra_definitions: list[StreamDefinition] | None = None,
        timings: RuntimeTimings = FAST,
        gap_scanner: GapRepairScanner | None = None,
    ) -> None:
        self.ws = FakeMarketWS(scripts)
        self.engine = create_async_engine(get_settings().database.dsn)
        self.lease = LiveManagerLease(self.engine, lease_name or f"rt_{uuid.uuid4().hex}")
        self.bus = MarketDataBus(Routes(routes or {BTC: "coinbase_exchange"}))
        definition = StreamDefinition(
            provider_id="coinbase_exchange",
            feed_id="ws",
            transport_factory=self.ws.factory,
            normalizer_factory=lambda lookup, clock: CoinbaseNormalizer(lookup, clock_ns=clock),
            provider_max=app_max,
            app_max=app_max,
            build_bars_from_trades=True,
            session_of=coinbase_definition(app_max).session_of,
            manager_options={"sleep": NoSleep(), "rng": lambda: 0.0, **(options or {})},
        )
        self.runtime = LiveMarketRuntime(
            definitions=[definition, *(extra_definitions or [])],
            unconfigured=unconfigured,
            bus=self.bus,
            lease=self.lease,
            session_factory=factory,
            store=HistoricalBarStore(tmp_path),
            timings=timings,
            gap_scanner=gap_scanner,
        )
        self.runtime.attach()
        self.task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> Harness:
        self.task = asyncio.create_task(self.runtime.run())
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.shutdown()
        await self.engine.dispose()

    async def shutdown(self) -> None:
        self.runtime.stop()
        if self.task is not None:
            await asyncio.wait_for(self.task, 10)

    def provider(self, provider_id: str = "coinbase_exchange") -> dict[str, Any]:
        return next(
            p for p in self.runtime.status()["providers"] if p["provider_id"] == provider_id
        )

    def state(self) -> str:
        return str(self.provider()["state"])

    def subscribe(self, client_id: str, *subs: tuple[uuid.UUID, list[str]]) -> dict[str, Any]:
        if client_id not in {c for c in self.bus._clients}:
            self.bus.connect(client_id)
        return self.bus.subscribe(client_id, request(*subs))


def stream(*steps: Any) -> ConnectionScript:
    """A provider connection that delivers ``steps`` and then stays open and quiet."""

    return ConnectionScript([*steps, Silence()])


async def test_nothing_connects_while_nobody_wants_a_stream(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    async with Harness(factory, tmp_path, [stream(match(1))]) as h:
        await eventually(lambda: h.runtime.owner, what="the runtime takes the lease")
        await asyncio.sleep(0.15)
        assert h.ws.transports == []  # no demand, no connection
        assert h.provider()["state"] == "IDLE" and h.provider()["wanted_instruments"] == 0


async def test_the_first_subscriber_opens_the_stream_and_events_reach_the_browser(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    async with Harness(factory, tmp_path, [stream(match(1), match(2))]) as h:
        ack = h.subscribe("alice", (BTC, ["trade"]))
        assert ack["accepted"][0]["provider_id"] == "coinbase_exchange"
        await eventually(lambda: h.state() == "CONNECTED", what="connected")
        assert h.ws.log[:2] == ["connect", "subscribe:BTC-USD"]
        await eventually(
            lambda: any(m.get("type") == "trade" for m in h.bus._clients["alice"].drain()),
            what="a trade envelope for the browser",
        )
        provider = h.provider()
        assert provider["subscribed"] == ["BTC-USD"] and provider["messages"] >= 2
        assert provider["quarantined"] == 0 and provider["sessions_started"] == 1
        assert provider["last_message_age_seconds"] is not None
        assert provider["last_message_age_seconds"] >= 0

        # the periodic flush writes the newest trade WHILE the stream is up, not only at the stop
        async def newest_trade_written() -> bool:
            async with factory() as session:
                return (
                    await session.execute(select(func.count()).select_from(LatestMarketTrade))
                ).scalar_one() == 1

        await eventually(newest_trade_written, what="a flush while running")
        assert h.runtime.status()["owner"] is True and h.runtime.status()["browser_clients"] == 1


async def test_two_subscribers_share_one_provider_subscription_and_the_last_one_closes_it(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    async with Harness(factory, tmp_path, [stream(match(1)), stream(match(50))]) as h:
        h.subscribe("alice", (BTC, ["trade"]))
        h.subscribe("bob", (BTC, ["trade"]))
        await eventually(lambda: h.state() == "CONNECTED", what="connected")
        assert [e for e in h.ws.log if e.startswith("subscribe")] == ["subscribe:BTC-USD"]
        h.bus.disconnect("alice")  # one of two leaves: the stream stays
        await asyncio.sleep(0.15)
        assert h.state() == "CONNECTED" and len(h.ws.transports) == 1
        h.bus.disconnect("bob")  # the last one leaves: it closes (idle grace is 0 here)
        await eventually(lambda: h.state() == "IDLE", what="idle after the last subscriber")
        assert h.ws.transports[0].closed is True
        h.subscribe("carol", (BTC, ["trade"]))  # and the next one opens a NEW connection
        await eventually(
            lambda: len(h.ws.transports) == 2 and h.state() == "CONNECTED", what="reopen"
        )
        assert h.provider()["sessions_started"] == 2


async def test_what_does_not_fit_the_budget_is_reported_not_hidden(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"), (ETH, "ETH-USD"))
    routes = {BTC: "coinbase_exchange", ETH: "coinbase_exchange"}
    async with Harness(factory, tmp_path, [stream(match(1))], routes=routes, app_max=1) as h:
        h.subscribe("alice", (BTC, ["bar_1m"]))  # the active chart outranks a watchlist trade
        h.subscribe("alice", (ETH, ["trade"]))
        await eventually(lambda: h.state() == "CONNECTED", what="connected")
        await eventually(lambda: h.provider()["snapshot_only"] == ["ETH-USD"], what="budget report")
        assert h.provider()["subscribed"] == ["BTC-USD"] and h.provider()["app_max"] == 1


async def test_a_rejected_login_halts_the_stream_and_is_never_retried_blindly(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    # only ONE connection is scripted: a second attempt raises AssertionError inside the factory
    async with Harness(factory, tmp_path, [auth_failure()]) as h:
        h.subscribe("alice", (BTC, ["trade"]))
        await eventually(lambda: h.state() == "AUTH_FAILED", what="halted on a rejected login")
        await asyncio.sleep(0.3)  # several restart delays pass
        provider = h.provider()
        assert provider["halted"] == "AUTH_FAILED" and len(h.ws.transports) == 1
        assert provider["sessions_started"] == 1 and "AssertionError" not in str(provider)


async def test_a_session_that_gives_up_is_restarted_and_the_error_stays_visible(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    down = ProviderError("coinbase_exchange", ProviderErrorCategory.TRANSIENT, "connection refused")
    scripts = [
        ConnectionScript(connect_error=down),
        ConnectionScript(connect_error=down),  # attempts exhausted: the session ends
        stream(match(1)),  # the restart works
    ]
    async with Harness(factory, tmp_path, scripts, options={"max_reconnect_attempts": 1}) as h:
        h.subscribe("alice", (BTC, ["trade"]))
        await eventually(
            lambda: h.provider()["sessions_started"] == 2 and h.state() == "CONNECTED",
            what="restart after the manager gave up",
        )
        assert "TRANSIENT" in str(
            h.provider()["last_error"]
        )  # the earlier failure is not forgotten


async def test_a_provider_this_process_does_not_run_is_counted_and_listed(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    why = {"alpaca": "Alpaca keys are not configured (ALPACA_API_KEY_ID not set)"}
    async with Harness(
        factory, tmp_path, [stream(match(1))], routes={BTC: "alpaca"}, unconfigured=why
    ) as h:
        h.subscribe("alice", (BTC, ["trade"]))
        status = h.runtime.status()
        assert status["unrouted_subscriptions"] == 1 and status["unconfigured"] == why
        await asyncio.sleep(0.1)
        assert h.ws.transports == []  # nothing was connected on its behalf


async def test_an_instrument_the_master_does_not_hold_is_reported_unmapped(
    factory: Factory, tmp_path: Path
) -> None:
    async with Harness(
        factory, tmp_path, [stream(match(1))], routes={GHOST: "coinbase_exchange"}
    ) as h:
        h.subscribe("alice", (GHOST, ["trade"]))
        await eventually(lambda: h.provider()["unmapped_instruments"] == 1, what="unmapped")
        assert h.ws.transports == [] and h.state() == "IDLE"


async def test_a_minute_built_from_coinbase_trades_reaches_the_browser_as_a_24_7_bar(
    factory: Factory, tmp_path: Path
) -> None:
    """Found live: bars built from Coinbase trades said UNKNOWN, so no session view of the chart
    (regular, continuous, extended) would ever hold them. Coinbase never closes."""

    await seed(factory, (BTC, "BTC-USD"))
    async with Harness(factory, tmp_path, [stream(match(1), match(2))]) as h:
        h.subscribe("alice", (BTC, ["bar_1m"]))
        await eventually(lambda: h.provider()["messages"] >= 2, what="two messages")
        await h.shutdown()  # the open minute is closed out and published
        bars = [m for m in h.bus._clients["alice"].drain() if m.get("type") == "bar"]
        assert bars, "no bar reached the browser"
        assert {b["payload"]["session_kind"] for b in bars} == {"CONTINUOUS_24_7"}


def test_only_coinbase_is_given_a_session_without_a_calendar() -> None:
    from trading_platform.marketdata.live_wiring import alpaca_definition
    from trading_platform.marketdata.livebars import unknown_session

    assert coinbase_definition(10).session_of(1_700_000_000 * 10**9) is SessionKind.CONTINUOUS_24_7
    assert alpaca_definition(
        "PKTESTKEYID0001", "test-secret-value-0002-not-real", 10
    ).session_of is (
        unknown_session
    )  # a US equity feed needs a calendar: until there is one it says UNKNOWN, never REGULAR


async def test_a_graceful_stop_writes_what_is_buffered_and_releases_the_lease(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    async with Harness(factory, tmp_path, [stream(match(1), match(2), match(3))]) as h:
        h.subscribe("alice", (BTC, ["trade"]))
        await eventually(lambda: h.provider()["messages"] >= 3, what="three messages")
        await h.shutdown()
        assert h.lease.held is False and h.runtime.owner is False
        assert h.ws.transports[0].closed is True
        async with factory() as session:
            trade = (await session.execute(select(LatestMarketTrade))).scalar_one()
            count = (
                await session.execute(select(func.count()).select_from(LatestMarketTrade))
            ).scalar_one()
        assert trade.provider_trade_id == "3" and count == 1  # the newest state, written at stop
        assert h.provider()["flush_failures"] == 0
        assert h.provider()["bars_written"] == 1  # the minute built from the three trades


async def test_a_second_process_does_not_stream_and_takes_over_when_the_first_stops(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    name = f"rt_{uuid.uuid4().hex}"
    async with Harness(factory, tmp_path, [stream(match(1))], lease_name=name) as first:
        await eventually(lambda: first.runtime.owner, what="the first takes the lease")
        async with Harness(factory, tmp_path, [stream(match(9))], lease_name=name) as second:
            second.subscribe("bob", (BTC, ["trade"]))
            await asyncio.sleep(0.2)
            assert second.runtime.owner is False and second.ws.transports == []  # no duplicate
            await first.shutdown()
            await eventually(lambda: second.runtime.owner, what="the second takes over")
            await eventually(lambda: second.state() == "CONNECTED", what="and streams")


async def test_losing_the_lease_stops_the_streams_and_the_runtime_takes_it_back(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    async with Harness(factory, tmp_path, [stream(match(1)), stream(match(20))]) as h:
        h.subscribe("alice", (BTC, ["trade"]))
        await eventually(lambda: h.state() == "CONNECTED", what="connected")
        connection = h.lease._connection
        assert connection is not None
        pid = (await connection.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        killer = create_async_engine(get_settings().database.dsn)
        try:
            async with killer.begin() as admin:
                await admin.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
        finally:
            await killer.dispose()
        await eventually(lambda: h.runtime.lease_losses == 1, what="the loss is noticed")
        assert h.ws.transports[0].closed is True  # the first stream was stopped at once
        # the demand is still there, so the runtime takes the lease back and streams again
        await eventually(
            lambda: (
                h.runtime.owner
                and h.provider()["sessions_started"] == 2
                and h.state() == "CONNECTED"
            ),
            what="recovery",
        )
        assert h.runtime.lease_lost is False and h.runtime.lease_losses == 1  # lost once, back now


async def test_a_database_that_refuses_the_lease_is_reported_and_retried(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    broken = Harness(factory, tmp_path, [stream(match(1))])
    calls = {"n": 0}
    real = broken.lease.acquire

    async def flaky() -> bool:
        calls["n"] += 1
        if calls["n"] < 3:
            raise ConnectionError("database unreachable")
        return await real()

    broken.lease.acquire = flaky  # type: ignore[method-assign]
    try:
        broken.task = asyncio.create_task(broken.runtime.run())
        await eventually(lambda: broken.runtime.lease_error == "ConnectionError", what="reported")
        await eventually(lambda: broken.runtime.owner, what="owner after the database came back")
        assert broken.runtime.lease_error is None
    finally:
        await broken.shutdown()
        await broken.engine.dispose()


async def test_an_entitlement_refusal_halts_the_stream_too(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    refused = ProviderError("alpaca", ProviderErrorCategory.ENTITLEMENT, "plan has no access")
    async with Harness(factory, tmp_path, [ConnectionScript(connect_error=refused)]) as h:
        h.subscribe("alice", (BTC, ["trade"]))
        await eventually(lambda: h.provider()["halted"] == "DISABLED", what="halted on DISABLED")
        await asyncio.sleep(0.3)
        assert len(h.ws.transports) == 1 and h.state() == "DISABLED"


async def test_a_dropped_connection_becomes_a_persisted_gap_for_the_streamed_instrument(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    scripts = [stream(match(1), Drop()), stream(match(500))]
    async with Harness(factory, tmp_path, scripts) as h:
        h.subscribe("alice", (BTC, ["trade"]))
        await eventually(lambda: h.provider()["reconnects"] >= 1, what="a reconnect")

        async def gap_stored() -> bool:
            async with factory() as session:
                rows = (await session.execute(select(MarketDataGap))).scalars().all()
            return any(
                g.instrument_id == BTC
                and g.reason == "WS_DISCONNECT"
                and g.provider_id == "coinbase_exchange"
                for g in rows
            )

        await eventually(gap_stored, what="the gap row")


async def test_the_last_subscriber_leaving_closes_the_stream_only_after_the_idle_grace(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    timings = replace(FAST, idle_close_seconds=0.6)
    async with Harness(factory, tmp_path, [stream(match(1))], timings=timings) as h:
        h.subscribe("alice", (BTC, ["trade"]))
        await eventually(lambda: h.state() == "CONNECTED", what="connected")
        h.bus.disconnect("alice")
        await asyncio.sleep(0.25)
        assert h.state() == "CONNECTED"  # still inside the grace: a quick reopen costs nothing
        await eventually(lambda: h.state() == "IDLE", within=3, what="closed after the grace")
        assert h.ws.transports[0].closed is True


async def test_an_instrument_stays_wanted_while_any_of_its_channels_is_subscribed(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    async with Harness(factory, tmp_path, [stream(match(1))]) as h:
        h.subscribe("alice", (BTC, ["trade", "bar_1m"]))
        await eventually(lambda: h.state() == "CONNECTED", what="connected")
        # the channel subscribed SECOND goes first: the first one must still be remembered
        h.bus.unsubscribe("alice", request((BTC, ["bar_1m"]), kind="unsubscribe"))
        await asyncio.sleep(0.2)
        assert h.state() == "CONNECTED" and h.provider()["wanted_instruments"] == 1
        h.bus.unsubscribe("alice", request((BTC, ["trade"]), kind="unsubscribe"))
        await eventually(lambda: h.state() == "IDLE", what="idle once no channel is left")
        assert h.provider()["wanted_instruments"] == 0


async def test_an_instruments_best_channel_decides_its_place_in_the_budget(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"), (ETH, "ETH-USD"))
    routes = {BTC: "coinbase_exchange", ETH: "coinbase_exchange"}
    async with Harness(factory, tmp_path, [stream(match(1))], routes=routes, app_max=1) as h:
        h.subscribe("alice", (ETH, ["trade"]))  # first in line, but only a watchlist trade
        h.subscribe("alice", (BTC, ["trade", "bar_1m"]))  # the active chart's bars outrank it
        await eventually(lambda: h.state() == "CONNECTED", what="connected")
        assert h.provider()["subscribed"] == ["BTC-USD"]
        assert h.provider()["snapshot_only"] == ["ETH-USD"]


async def test_a_session_that_gave_up_waits_the_restart_delay_before_trying_again(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    down = ProviderError("coinbase_exchange", ProviderErrorCategory.TRANSIENT, "connection refused")
    scripts = [
        ConnectionScript(connect_error=down),
        ConnectionScript(connect_error=down),
        stream(match(1)),
    ]
    timings = replace(FAST, restart_delay_seconds=0.8)
    options = {"max_reconnect_attempts": 1}
    async with Harness(factory, tmp_path, scripts, options=options, timings=timings) as h:
        h.subscribe("alice", (BTC, ["trade"]))
        await eventually(lambda: h.state() == "RESTART_PENDING", what="waiting to restart")
        await asyncio.sleep(0.3)  # well inside the delay
        assert h.provider()["sessions_started"] == 1 and h.state() == "RESTART_PENDING"
        await eventually(
            lambda: h.state() == "CONNECTED", within=5, what="restarted after the delay"
        )
        assert h.provider()["sessions_started"] == 2


async def test_coming_back_inside_the_grace_starts_a_fresh_grace_next_time(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    timings = replace(FAST, idle_close_seconds=0.8)
    async with Harness(factory, tmp_path, [stream(match(1))], timings=timings) as h:
        h.subscribe("alice", (BTC, ["trade"]))
        await eventually(lambda: h.state() == "CONNECTED", what="connected")
        h.bus.disconnect("alice")
        await asyncio.sleep(0.5)  # most of the grace has run
        h.subscribe("bob", (BTC, ["trade"]))  # demand returns: the timer must be forgotten
        await asyncio.sleep(0.2)
        h.bus.disconnect("bob")
        await asyncio.sleep(0.5)  # 0.7 s since the FIRST departure, only 0.5 s since this one
        assert h.state() == "CONNECTED"
        await eventually(lambda: h.state() == "IDLE", within=3, what="closed after a full grace")
        assert len(h.ws.transports) == 1  # it never reconnected in between


class _Held:
    """What the borrowed lease looks at: a lease that is, or is not, held."""

    def __init__(self, held: bool) -> None:
        self.held = held


async def test_the_borrowed_lease_reports_what_the_real_one_holds_and_never_releases_it() -> None:
    from trading_platform.marketdata.live_runtime import _BorrowedLease

    mine, gone = _BorrowedLease(_Held(True)), _BorrowedLease(_Held(False))  # type: ignore[arg-type]
    assert await mine.acquire() is True and await mine.is_still_held() is True
    assert await gone.acquire() is False and await gone.is_still_held() is False
    assert await mine.release() is None  # the runtime releases the real lease, not a service


def test_the_status_never_carries_a_credential_shaped_value() -> None:
    from trading_platform.marketdata.live_wiring import alpaca_definition

    definition = alpaca_definition("PKTESTKEYID0001", "test-secret-value-0002-not-real", 28)
    assert "PKTESTKEYID0001" not in repr(definition) and "test-secret-value" not in repr(definition)
    assert definition.provider_max == 30 and definition.app_max == 28
    assert definition.build_bars_from_trades is False


@pytest.mark.parametrize("app_max", [1, 28, 40])
def test_the_alpaca_application_ceiling_never_exceeds_the_documented_provider_limit(
    app_max: int,
) -> None:
    from trading_platform.marketdata.live_wiring import alpaca_definition

    definition = alpaca_definition("k", "s", app_max)
    assert definition.app_max == min(app_max, 30) and definition.provider_max == 30


# -- the gap scanner inside the runtime (CLOSEOUT 04-04; ADR-0084) ------------------------------
SCAN = replace(FAST, gap_scan_seconds=0.05)


async def add_live_gap(factory: Factory, start_minute: int = 0) -> uuid.UUID:
    from tests.unit.marketdata.test_canonical_models import MIN, T0
    from trading_platform.marketdata import repository as repo
    from trading_platform.marketdata.enums import GapReason
    from trading_platform.marketdata.gaps import DetectedGap

    start, end = T0 + start_minute * MIN, T0 + (start_minute + 5) * MIN
    async with factory() as session:
        await repo.record_gaps(
            session,
            [DetectedGap(start, end, 5, GapReason.WS_DISCONNECT)],
            instrument_id=BTC,
            provider_id="coinbase_exchange",
            feed_id="ws",
            data_kind="bars",
            timeframe_seconds=60,
            detected_at=datetime.now(UTC) - timedelta(hours=1),
        )
        await session.commit()
        return (
            await session.execute(
                select(MarketDataGap.gap_id).where(MarketDataGap.start_ns == start)
            )
        ).scalar_one()


def real_scanner(factory: Factory) -> GapRepairScanner:
    return GapRepairScanner(session_factory=factory, clock=SystemClock())


async def queued_repairs(factory: Factory) -> list[Any]:
    from trading_platform.db.models.job import Job

    async with factory() as session:
        return list(
            (await session.execute(select(Job).where(Job.job_type == "market_data.gap_repair")))
            .scalars()
            .all()
        )


async def test_the_owner_queues_repairs_for_the_gaps_that_are_due_and_keeps_scanning(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    first = await add_live_gap(factory)
    scanner = real_scanner(factory)
    async with Harness(factory, tmp_path, [], timings=SCAN, gap_scanner=scanner) as h:
        await eventually(lambda: scanner.enqueued == 1, what="the first gap is queued at once")
        second = await add_live_gap(factory, start_minute=20)  # found by a LATER scan
        await eventually(lambda: scanner.enqueued == 2, what="and a later gap by the timer")
        keys = {j.payload["gap_id"] for j in await queued_repairs(factory)}
        assert keys == {str(first), str(second)}
        status = h.runtime.status()["gap_repair"]
        assert status["enqueued"] == 2 and status["scans"] >= 2 and status["last_error"] is None


async def test_a_runtime_without_a_scanner_reports_no_gap_repair(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    async with Harness(factory, tmp_path, []) as h:
        await eventually(lambda: h.runtime.owner, what="owner")
        assert h.runtime.status()["gap_repair"] is None


async def test_a_process_that_does_not_own_the_lease_does_not_scan(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    await add_live_gap(factory)
    name = f"rt_{uuid.uuid4().hex}"
    async with Harness(factory, tmp_path, [], lease_name=name, timings=SCAN) as first:
        await eventually(lambda: first.runtime.owner, what="the first takes the lease")
        idle = real_scanner(factory)
        async with Harness(
            factory, tmp_path, [], lease_name=name, timings=SCAN, gap_scanner=idle
        ) as second:
            await asyncio.sleep(0.3)
            assert second.runtime.owner is False and idle.scans == 0  # standby: no scan
            await first.shutdown()
            await eventually(lambda: second.runtime.owner, what="the second takes over")
            await eventually(lambda: idle.enqueued == 1, what="and now it queues the repair")


async def test_a_gap_on_an_instrument_a_browser_watches_is_queued_ahead(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    await add_live_gap(factory)
    scanner = real_scanner(factory)
    async with Harness(factory, tmp_path, [stream(match(1))], timings=SCAN) as h:
        h.subscribe("alice", (BTC, ["trade"]))
        await eventually(lambda: h.state() == "CONNECTED", what="connected")
        # the runtime hands its own demand to a scanner it is given
        h.runtime._gap_scanner = scanner
        scanner.bind_demand(h.runtime.has_demand)
        assert h.runtime.has_demand(BTC) is True and h.runtime.has_demand(ETH) is False
        await scanner.scan_once()
        (job,) = await queued_repairs(factory)
        assert job.priority == 40 and job.payload["demand"] is True


async def test_a_scan_that_fails_never_stops_the_streams(factory: Factory, tmp_path: Path) -> None:
    await seed(factory, (BTC, "BTC-USD"))

    class Failing(GapRepairScanner):
        async def scan_once(self):  # type: ignore[no-untyped-def]
            raise RuntimeError("the database blinked")

    scanner = Failing(
        session_factory=factory,
        clock=SystemClock(),
    )
    async with Harness(
        factory, tmp_path, [stream(match(1))], timings=SCAN, gap_scanner=scanner
    ) as h:
        await eventually(
            lambda: scanner.last_error == "RuntimeError", what="the failure is reported"
        )
        h.subscribe("alice", (BTC, ["trade"]))
        await eventually(lambda: h.state() == "CONNECTED", what="streaming goes on")
        assert h.runtime.owner is True
        assert h.runtime.status()["gap_repair"]["last_error"] == "RuntimeError"


async def test_stopping_the_runtime_ends_the_scanner_with_it(
    factory: Factory, tmp_path: Path
) -> None:
    await seed(factory, (BTC, "BTC-USD"))
    scanner = real_scanner(factory)
    h = Harness(
        factory, tmp_path, [], timings=replace(SCAN, gap_scan_seconds=3600), gap_scanner=scanner
    )
    async with h:
        await eventually(lambda: scanner.scans == 1, what="the first scan")
    # the hour-long wait did not hold the stop up: __aexit__ returned within its own 10 s limit
    assert h.task is not None and h.task.done()
