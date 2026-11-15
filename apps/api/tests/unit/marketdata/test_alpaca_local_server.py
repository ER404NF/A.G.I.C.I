"""The Alpaca WebSocket transport over a REAL socket, against a local server that speaks the
documented protocol (CLOSEOUT 04-03; M4.9-M4.12). Read from Alpaca's documentation on 2026-11-05:
a ``connected`` welcome, an ``auth`` message answered by ``authenticated``, ``subscribe`` answered
by a ``subscription`` message, data in arrays, ``{"T":"error","code":N}`` for failures.

Unlike ``test_alpaca_ws_transport.py`` (which replaces ``websockets.connect``) this opens a genuine
TCP WebSocket on 127.0.0.1, so framing, the handshake, close handling and real timing are
exercised. It proves the client against OUR reading of the documentation, not against Alpaca: that
needs the owner's keys (OWNER-ACTIONS 2).
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Any

import pytest
from websockets.asyncio.server import ServerConnection, serve

from trading_platform.marketdata.freshness import ConnectionState
from trading_platform.marketdata.live_manager import GapNotice, LiveManager
from trading_platform.marketdata.live_runtime import StreamDefinition
from trading_platform.marketdata.live_wiring import alpaca_definition
from trading_platform.marketdata.providers import alpaca_ws_transport as module
from trading_platform.marketdata.providers.alpaca_ws_transport import AlpacaWsTransport
from trading_platform.marketdata.providers.contracts import ProviderEvent
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.subscriptions import StreamPriority, SubscriptionBudget

KEY, SECRET = "PKTESTKEYID0001", "test-secret-value-0002-not-real"  # made up, not credentials
AAPL = uuid.UUID(int=1)


def frame(*messages: dict[str, Any]) -> str:
    return json.dumps(list(messages))


TRADE = {
    "T": "t",
    "S": "AAPL",
    "i": 101,
    "x": "V",
    "p": 190.12,
    "s": 100,
    "c": ["@"],
    "z": "C",
    "t": "2026-01-02T15:30:00.123456789Z",
}
BAR = {
    "T": "b",
    "S": "AAPL",
    "o": 190.0,
    "h": 190.5,
    "l": 189.9,
    "c": 190.12,
    "v": 1200,
    "n": 14,
    "vw": 190.2,
    "t": "2026-01-02T15:30:00Z",
}


class Server:
    """What a local Alpaca stand-in saw, and how it should behave on the next connection."""

    def __init__(self) -> None:
        self.connections = 0
        self.received: list[dict[str, Any]] = []
        self.data: list[list[str]] = [[frame(TRADE, BAR)]]  # per connection: frames after subscribe
        self.login_error: int | None = None
        self.silent_welcome = False
        self.close_after_data: set[int] = set()  # connection numbers the server drops
        self.raw_frames_before_data: list[str] = []

    async def handle(self, connection: ServerConnection) -> None:
        self.connections += 1
        number = self.connections
        if self.silent_welcome:
            await asyncio.sleep(5)
            return
        await connection.send(frame({"T": "success", "msg": "connected"}))
        auth = json.loads(await connection.recv())
        self.received.append(auth)
        if auth != {"action": "auth", "key": KEY, "secret": SECRET}:
            await connection.send(frame({"T": "error", "code": 402, "msg": f"auth failed {KEY}"}))
            await connection.close()
            return
        if self.login_error is not None:
            await connection.send(frame({"T": "error", "code": self.login_error, "msg": "no"}))
            await connection.close()
            return
        await connection.send(frame({"T": "success", "msg": "authenticated"}))
        async for raw in connection:
            message = json.loads(raw)
            self.received.append(message)
            if message.get("action") != "subscribe":
                continue
            await connection.send(
                frame(
                    {
                        "T": "subscription",
                        "trades": message["trades"],
                        "quotes": [],
                        "bars": message["bars"],
                    }
                )
            )
            for junk in self.raw_frames_before_data:
                await connection.send(junk)
            script = self.data[min(number - 1, len(self.data) - 1)]
            for item in script:
                await connection.send(item)
            if number in self.close_after_data:
                await connection.close()
                return


@asynccontextmanager
async def running(server: Server) -> AsyncIterator[str]:
    async with serve(server.handle, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        yield f"ws://127.0.0.1:{port}"


class Recorder:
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
    def __init__(self) -> None:
        self.now = 1_800_000_000 * 10**9

    def __call__(self) -> int:
        self.now += 10_000_000
        return self.now


async def no_sleep(seconds: float) -> None:
    await asyncio.sleep(0)


def manager_for(url: str, sink: Recorder, *, key: str = KEY, attempts: int = 8) -> LiveManager:
    definition: StreamDefinition = alpaca_definition(key, SECRET, 28, url=url)
    budget = SubscriptionBudget(provider_max=30, app_max=28)
    budget.want("AAPL", StreamPriority.ACTIVE_CHART)
    clock = Ticker()
    return LiveManager(
        transport_factory=definition.transport_factory,
        normalizer=definition.normalizer_factory(lambda s: AAPL if s == "AAPL" else None, clock),
        budget=budget,
        sink=sink,
        clock_ns=clock,
        sleep=no_sleep,
        rng=lambda: 0.0,
        max_reconnect_attempts=attempts,
    )


async def until(
    check: Callable[[], bool | Awaitable[bool]], what: str, within: float = 5.0
) -> None:
    deadline = asyncio.get_running_loop().time() + within
    while not check():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"did not happen within {within}s: {what}")
        await asyncio.sleep(0.01)


class TestTheTransportOverARealSocket:
    async def test_login_subscribe_and_a_multi_message_frame_arrive_intact(self) -> None:
        server = Server()
        async with running(server) as url:
            transport = AlpacaWsTransport(KEY, SECRET, url=url)
            try:
                await transport.connect()
                await transport.subscribe(frozenset({"MSFT", "AAPL"}))
                batches = []
                async for batch in transport.messages():
                    batches.append(batch)
                    if len(batches) == 1:
                        break
            finally:
                await transport.close()
        assert server.received[0] == {"action": "auth", "key": KEY, "secret": SECRET}
        assert server.received[1] == {
            "action": "subscribe",
            "trades": ["AAPL", "MSFT"],
            "bars": ["AAPL", "MSFT"],
        }
        assert [m["T"] for m in batches[0]] == ["t", "b"]  # one frame, two messages, in order
        assert batches[0][0]["p"] == 190.12

    async def test_the_subscription_acknowledgement_is_consumed_not_passed_on(self) -> None:
        server = Server()
        server.data = [[]]  # nothing after the acknowledgement
        async with running(server) as url:
            transport = AlpacaWsTransport(KEY, SECRET, url=url)
            try:
                await transport.connect()
                await transport.subscribe(frozenset({"AAPL"}))
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(transport.messages().__anext__(), 0.3)
            finally:
                await transport.close()

    async def test_a_wrong_key_is_an_auth_error_and_the_server_text_is_not_repeated(self) -> None:
        server = Server()
        async with running(server) as url:
            transport = AlpacaWsTransport("PKWRONGKEY000001", SECRET, url=url)
            with pytest.raises(ProviderError) as excinfo:
                await transport.connect()
            await transport.close()
        assert excinfo.value.category is ProviderErrorCategory.AUTH and not excinfo.value.retryable
        assert KEY not in str(excinfo.value) and "PKWRONGKEY000001" not in str(excinfo.value)

    async def test_a_server_that_never_welcomes_us_is_a_retryable_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(module, "AUTH_TIMEOUT_SECONDS", 0.2)
        server = Server()
        server.silent_welcome = True
        async with running(server) as url:
            transport = AlpacaWsTransport(KEY, SECRET, url=url)
            with pytest.raises(ProviderError) as excinfo:
                await transport.connect()
            await transport.close()
        assert excinfo.value.category is ProviderErrorCategory.TRANSIENT and excinfo.value.retryable

    async def test_a_port_nobody_listens_on_is_a_retryable_error(self) -> None:
        transport = AlpacaWsTransport(KEY, SECRET, url="ws://127.0.0.1:9")
        with pytest.raises(ProviderError) as excinfo:
            await transport.connect()
        assert excinfo.value.category is ProviderErrorCategory.TRANSIENT and excinfo.value.retryable


class TestThroughTheLiveManager:
    async def test_real_frames_become_canonical_events(self) -> None:
        server, sink = Server(), Recorder()
        async with running(server) as url:
            manager = manager_for(url, sink)
            task = asyncio.create_task(manager.run())
            await until(lambda: len(sink.events) >= 2, "a trade and a bar")
            manager.stop()
            await asyncio.wait_for(task, 5)
        trade = next(e.trade for e in sink.events if e.trade is not None)
        bar = next(e.bar for e in sink.events if e.bar is not None)
        assert trade.price == Decimal("190.12") and trade.instrument_id == AAPL
        assert (trade.provider_id, trade.feed_id) == ("alpaca", "iex")
        assert bar.close == Decimal("190.12") and bar.trade_count == 14
        assert manager.status.quarantined == 0 and ConnectionState.CONNECTED in sink.states

    async def test_a_rejected_login_stops_the_manager_for_good(self) -> None:
        server, sink = Server(), Recorder()
        async with running(server) as url:
            manager = manager_for(url, sink, key="PKWRONGKEY000001")
            await asyncio.wait_for(manager.run(), 5)
        assert sink.states[-1] is ConnectionState.AUTH_FAILED
        assert server.connections == 1  # never retried

    async def test_a_dropped_connection_reconnects_and_resubscribes_and_records_the_gap(
        self,
    ) -> None:
        server, sink = Server(), Recorder()
        server.close_after_data = {1}
        second = {**TRADE, "i": 102, "p": 190.5, "t": "2026-01-02T15:31:00.000000001Z"}
        server.data = [[frame(TRADE)], [frame(second)]]
        async with running(server) as url:
            manager = manager_for(url, sink)
            task = asyncio.create_task(manager.run())
            await until(
                lambda: sum(1 for e in sink.events if e.trade is not None) >= 2,
                "a trade on each connection",
            )
            manager.stop()
            await asyncio.wait_for(task, 5)
        subscribes = [m for m in server.received if m.get("action") == "subscribe"]
        assert server.connections >= 2 and len(subscribes) >= 2  # it resubscribed after the drop
        assert manager.status.reconnects >= 1
        assert [g.reason.value for g in sink.gaps] == ["WS_DISCONNECT"]  # and said what it missed

    async def test_a_malformed_frame_is_dropped_and_the_stream_goes_on(self) -> None:
        server, sink = Server(), Recorder()
        server.raw_frames_before_data = ["not json", "[1, 2]", "42"]
        async with running(server) as url:
            manager = manager_for(url, sink)
            task = asyncio.create_task(manager.run())
            await until(lambda: len(sink.events) >= 2, "the data after the junk")
            manager.stop()
            await asyncio.wait_for(task, 5)
        assert manager.status.quarantined == 0 and server.connections == 1

    async def test_a_connection_limit_error_is_retried_not_fatal(self) -> None:
        server, sink = Server(), Recorder()
        server.login_error = 406
        async with running(server) as url:
            manager = manager_for(url, sink, attempts=2)
            await asyncio.wait_for(manager.run(), 5)
        assert server.connections >= 2  # 406 is transient: it tried again
        assert ConnectionState.AUTH_FAILED not in sink.states
