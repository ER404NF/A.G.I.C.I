"""Alpaca real WebSocket transport (M4.9-M4.12, M4.124; CLOSEOUT 04-01).

No network: ``websockets.connect`` is monkeypatched to a scripted connection that speaks the
documented protocol (read from Alpaca's documentation on 2026-11-05): a ``connected`` welcome,
an ``auth`` message answered by ``authenticated``, ``subscribe`` answered by a ``subscription``
message, data points in arrays, and ``{"T":"error","code":N,"msg":...}`` for failures. Nothing
here proves the real service behaves so: that needs the owner's keys (OWNER-ACTIONS 2).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from decimal import Decimal
from typing import Any

import pytest
from websockets.exceptions import ConnectionClosedError, InvalidHandshake

from trading_platform.marketdata.enums import TradeStatus
from trading_platform.marketdata.freshness import ConnectionState
from trading_platform.marketdata.live_manager import GapNotice, LiveManager, MarketTransport
from trading_platform.marketdata.providers import alpaca_ws_transport as module
from trading_platform.marketdata.providers.alpaca_ws_transport import (
    AlpacaWsTransport,
    error_from_control,
)
from trading_platform.marketdata.providers.contracts import ProviderEvent
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.providers.messages import AlpacaNormalizer
from trading_platform.marketdata.subscriptions import StreamPriority, SubscriptionBudget

KEY_ID = "PKTESTKEYID0001"  # made-up values for these tests, not credentials
SECRET = "test-secret-value-0002-not-real"
AAPL = uuid.UUID(int=1)

CONNECTED = json.dumps([{"T": "success", "msg": "connected"}])
AUTHENTICATED = json.dumps([{"T": "success", "msg": "authenticated"}])


def error_frame(code: int, msg: str = "boom") -> str:
    return json.dumps([{"T": "error", "code": code, "msg": msg}])


def trade_frame(*prices: str) -> str:
    return json.dumps(
        [
            {
                "T": "t",
                "S": "AAPL",
                "i": 100 + index,
                "x": "V",
                "p": price,
                "s": 100,
                "c": ["@"],
                "z": "C",
                "t": "2026-01-02T15:30:00.123456789Z",
            }
            for index, price in enumerate(prices)
        ]
    )


class FakeInvalidStatus(Exception):
    def __init__(self, status_code: int) -> None:
        self.response = type("Response", (), {"status_code": status_code})()


class FakeConnection:
    """One scripted connection: ``recv`` and iteration read the same queue of frames."""

    def __init__(
        self,
        frames: Sequence[str] = (CONNECTED, AUTHENTICATED),
        *,
        close_with: Exception | None = None,
        hang_on_recv: bool = False,
    ) -> None:
        self._frames = list(frames)
        self._close_with = close_with
        self._hang = hang_on_recv
        self.sent: list[dict[str, Any]] = []
        self.closed = False
        self.close_calls = 0

    async def send(self, text: str) -> None:
        self.sent.append(json.loads(text))

    async def recv(self) -> str:
        if self._hang:
            await asyncio.sleep(30)
        if self._frames:
            return self._frames.pop(0)
        if self._close_with is not None:
            raise self._close_with
        await asyncio.sleep(30)
        raise AssertionError("unreachable")

    def __aiter__(self) -> AsyncIterator[str]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[str]:
        while self._frames:
            yield self._frames.pop(0)
        if self._close_with is not None:
            raise self._close_with

    async def close(self) -> None:
        self.closed = True
        self.close_calls += 1


def patch_connect(monkeypatch: pytest.MonkeyPatch, result: object) -> list[tuple[str, dict]]:
    calls: list[tuple[str, dict]] = []

    async def fake_connect(url: str, **kwargs: Any) -> object:
        calls.append((url, kwargs))
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(module.websockets, "connect", fake_connect)
    return calls


def transport(**kwargs: Any) -> AlpacaWsTransport:
    return AlpacaWsTransport(KEY_ID, SECRET, **kwargs)


class TestLogin:
    async def test_it_connects_to_the_documented_iex_url_and_authenticates_by_message(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection()
        calls = patch_connect(monkeypatch, connection)
        await transport().connect()
        assert calls[0][0] == "wss://stream.data.alpaca.markets/v2/iex"
        assert calls[0][1] == {"open_timeout": 10, "logger": module._WIRE}
        assert connection.sent == [{"action": "auth", "key": KEY_ID, "secret": SECRET}]

    async def test_the_keys_are_not_in_the_url_or_the_connect_arguments(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = patch_connect(monkeypatch, FakeConnection())
        await transport().connect()
        assert KEY_ID not in repr(calls) and SECRET not in repr(calls)

    async def test_a_custom_url_such_as_the_test_stream_is_used_as_given(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = patch_connect(monkeypatch, FakeConnection())
        await transport(url="wss://stream.data.alpaca.markets/v2/test").connect()
        assert calls[0][0].endswith("/v2/test")

    async def test_auth_is_not_sent_before_the_welcome_arrives(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection(frames=[error_frame(500)])
        patch_connect(monkeypatch, connection)
        with pytest.raises(ProviderError):
            await transport().connect()
        assert connection.sent == []

    @pytest.mark.parametrize(
        ("code", "category", "retryable"),
        [
            (400, ProviderErrorCategory.INVALID_REQUEST, False),
            (401, ProviderErrorCategory.AUTH, False),
            (402, ProviderErrorCategory.AUTH, False),
            (403, ProviderErrorCategory.INVALID_REQUEST, False),
            (404, ProviderErrorCategory.TRANSIENT, True),
            (405, ProviderErrorCategory.INVALID_REQUEST, False),
            (406, ProviderErrorCategory.TRANSIENT, True),
            (407, ProviderErrorCategory.TRANSIENT, True),
            (409, ProviderErrorCategory.ENTITLEMENT, False),
            (410, ProviderErrorCategory.INVALID_REQUEST, False),
            (500, ProviderErrorCategory.TRANSIENT, True),
        ],
    )
    async def test_every_documented_error_code_has_a_category_at_login(
        self,
        monkeypatch: pytest.MonkeyPatch,
        code: int,
        category: ProviderErrorCategory,
        retryable: bool,
    ) -> None:
        patch_connect(monkeypatch, FakeConnection(frames=[CONNECTED, error_frame(code)]))
        with pytest.raises(ProviderError) as excinfo:
            await transport().connect()
        assert excinfo.value.category is category
        assert excinfo.value.retryable is retryable
        assert f"stream error {code}" in str(excinfo.value)

    async def test_a_rejected_login_never_echoes_the_keys(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        frames = [CONNECTED, error_frame(402, f"auth failed for {KEY_ID} {SECRET}")]
        patch_connect(monkeypatch, FakeConnection(frames=frames))
        with pytest.raises(ProviderError) as excinfo:
            await transport().connect()
        assert KEY_ID not in str(excinfo.value) and SECRET not in str(excinfo.value)
        assert KEY_ID not in excinfo.value.safe_message
        assert SECRET not in excinfo.value.safe_message

    async def test_a_welcome_that_is_something_else_is_a_schema_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection(frames=[json.dumps([{"T": "success", "msg": "hello"}])])
        patch_connect(monkeypatch, connection)
        with pytest.raises(ProviderError) as excinfo:
            await transport().connect()
        assert excinfo.value.category is ProviderErrorCategory.SCHEMA
        assert connection.sent == []

    async def test_an_auth_answer_that_is_not_authenticated_is_a_schema_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        patch_connect(monkeypatch, FakeConnection(frames=[CONNECTED, CONNECTED]))
        with pytest.raises(ProviderError) as excinfo:
            await transport().connect()
        assert excinfo.value.category is ProviderErrorCategory.SCHEMA

    async def test_a_server_that_stays_silent_is_a_retryable_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(module, "AUTH_TIMEOUT_SECONDS", 0.01)
        patch_connect(monkeypatch, FakeConnection(hang_on_recv=True))
        with pytest.raises(ProviderError) as excinfo:
            await transport().connect()
        assert excinfo.value.category is ProviderErrorCategory.TRANSIENT and excinfo.value.retryable

    async def test_the_server_closing_during_login_is_a_retryable_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection(
            frames=[CONNECTED], close_with=ConnectionClosedError(None, None)
        )
        patch_connect(monkeypatch, connection)
        with pytest.raises(ProviderError) as excinfo:
            await transport().connect()
        assert excinfo.value.category is ProviderErrorCategory.TRANSIENT

    async def test_a_login_frame_that_is_not_json_is_a_parse_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        patch_connect(monkeypatch, FakeConnection(frames=["<html>"]))
        with pytest.raises(ProviderError) as excinfo:
            await transport().connect()
        assert excinfo.value.category is ProviderErrorCategory.PARSE

    async def test_the_documented_connection_timeout_is_ten_seconds(self) -> None:
        assert module.AUTH_TIMEOUT_SECONDS == 10.0


class TestHandshake:
    async def test_a_429_handshake_is_a_retryable_rate_limit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(module, "InvalidStatus", FakeInvalidStatus)
        patch_connect(monkeypatch, FakeInvalidStatus(429))
        with pytest.raises(ProviderError) as excinfo:
            await transport().connect()
        assert excinfo.value.category is ProviderErrorCategory.RATE_LIMIT
        assert excinfo.value.http_status == 429

    async def test_a_401_handshake_is_an_auth_error_that_is_not_retried(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(module, "InvalidStatus", FakeInvalidStatus)
        patch_connect(monkeypatch, FakeInvalidStatus(401))
        with pytest.raises(ProviderError) as excinfo:
            await transport().connect()
        assert excinfo.value.category is ProviderErrorCategory.AUTH and not excinfo.value.retryable

    async def test_a_failed_handshake_is_transient(self, monkeypatch: pytest.MonkeyPatch) -> None:
        patch_connect(monkeypatch, InvalidHandshake("bad upgrade"))
        with pytest.raises(ProviderError) as excinfo:
            await transport().connect()
        assert excinfo.value.category is ProviderErrorCategory.TRANSIENT

    async def test_a_refused_tcp_connection_is_transient(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        patch_connect(monkeypatch, ConnectionRefusedError())
        with pytest.raises(ProviderError) as excinfo:
            await transport().connect()
        assert excinfo.value.category is ProviderErrorCategory.TRANSIENT and excinfo.value.retryable
        assert "ConnectionRefusedError" in str(excinfo.value)


class TestErrorFrames:
    @pytest.mark.parametrize(
        "message",
        [
            {"T": "error", "code": 999, "msg": "new code"},
            {"T": "error", "code": "406", "msg": "string code"},
            {"T": "error", "code": True, "msg": "bool code"},
            {"T": "error", "code": [406], "msg": "a list is not hashable"},
            {"T": "error", "code": {"n": 406}, "msg": "nor is an object"},
            {"T": "error", "code": None, "msg": "null code"},
            {"T": "error", "msg": "no code"},
        ],
    )
    def test_an_undocumented_or_malformed_code_is_unknown_and_not_retried(
        self, message: dict[str, Any]
    ) -> None:
        error = error_from_control(message)
        assert error.category is ProviderErrorCategory.UNKNOWN and not error.retryable

    @pytest.mark.parametrize(
        ("code", "meaning"),
        [
            (400, "invalid syntax"),
            (401, "not authenticated"),
            (402, "auth failed"),
            (403, "already authenticated"),
            (404, "auth timeout"),
            (405, "symbol limit exceeded"),
            (406, "connection limit exceeded"),
            (407, "slow client"),
            (409, "insufficient subscription"),
            (410, "invalid subscribe action for this feed"),
            (500, "internal error"),
        ],
    )
    def test_each_documented_code_is_described_in_our_words_not_the_servers(
        self, code: int, meaning: str
    ) -> None:
        error = error_from_control({"T": "error", "code": code, "msg": f"SERVER TEXT {SECRET}"})
        assert str(error).endswith(f"stream error {code}: {meaning}")
        assert "SERVER TEXT" not in str(error) and SECRET not in str(error)

    def test_the_servers_text_is_never_copied_whatever_it_says(self) -> None:
        text = f"echo {KEY_ID} {SECRET} " + "x" * 500
        shown = str(error_from_control({"T": "error", "code": 999, "msg": text}))
        assert KEY_ID not in shown and SECRET not in shown and "xxxx" not in shown


class TestSubscribe:
    async def connected(
        self, monkeypatch: pytest.MonkeyPatch, **kwargs: Any
    ) -> tuple[AlpacaWsTransport, FakeConnection]:
        connection = FakeConnection()
        patch_connect(monkeypatch, connection)
        subject = transport(**kwargs)
        await subject.connect()
        connection.sent.clear()
        return subject, connection

    async def test_subscribe_names_every_symbol_on_each_default_channel(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        subject, connection = await self.connected(monkeypatch)
        await subject.subscribe(frozenset({"MSFT", "AAPL"}))
        assert connection.sent == [
            {"action": "subscribe", "trades": ["AAPL", "MSFT"], "bars": ["AAPL", "MSFT"]}
        ]

    async def test_the_channels_can_be_chosen(self, monkeypatch: pytest.MonkeyPatch) -> None:
        subject, connection = await self.connected(
            monkeypatch, channels=("trades", "quotes", "bars")
        )
        await subject.subscribe(frozenset({"AAPL"}))
        assert connection.sent == [
            {"action": "subscribe", "trades": ["AAPL"], "quotes": ["AAPL"], "bars": ["AAPL"]}
        ]

    async def test_unsubscribe_uses_the_documented_action(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        subject, connection = await self.connected(monkeypatch)
        await subject.unsubscribe(frozenset({"AAPL"}))
        assert connection.sent == [{"action": "unsubscribe", "trades": ["AAPL"], "bars": ["AAPL"]}]

    async def test_an_empty_set_sends_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        subject, connection = await self.connected(monkeypatch)
        await subject.subscribe(frozenset())
        await subject.unsubscribe(frozenset())
        assert connection.sent == []

    async def test_sending_on_a_closed_socket_is_a_retryable_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        subject, connection = await self.connected(monkeypatch)

        async def fail(text: str) -> None:
            raise ConnectionClosedError(None, None)

        connection.send = fail  # type: ignore[method-assign]
        with pytest.raises(ProviderError) as excinfo:
            await subject.subscribe(frozenset({"AAPL"}))
        assert excinfo.value.category is ProviderErrorCategory.TRANSIENT

    async def test_using_the_transport_before_connect_is_a_programming_error(self) -> None:
        with pytest.raises(RuntimeError):
            await transport().subscribe(frozenset({"AAPL"}))
        with pytest.raises(RuntimeError):
            [m async for m in transport().messages()]


class TestMessages:
    async def start(
        self, monkeypatch: pytest.MonkeyPatch, frames: Sequence[str], **kwargs: Any
    ) -> AlpacaWsTransport:
        patch_connect(
            monkeypatch, FakeConnection(frames=[CONNECTED, AUTHENTICATED, *frames], **kwargs)
        )
        subject = transport()
        await subject.connect()
        return subject

    async def test_data_points_are_yielded_together_in_the_order_they_arrived(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        subject = await self.start(
            monkeypatch, [trade_frame("190.10", "190.20"), trade_frame("190.30")]
        )
        received = [batch async for batch in subject.messages()]
        assert [[m["p"] for m in batch] for batch in received] == [["190.10", "190.20"], ["190.30"]]

    async def test_control_messages_are_consumed_and_not_passed_on(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        subscription = json.dumps(
            [{"T": "subscription", "trades": ["AAPL"], "quotes": [], "bars": []}]
        )
        success = json.dumps([{"T": "success", "msg": "authenticated"}])
        subject = await self.start(monkeypatch, [subscription, success, trade_frame("190.10")])
        received = [batch async for batch in subject.messages()]
        assert len(received) == 1 and received[0][0]["T"] == "t"

    async def test_a_control_message_mixed_into_a_data_frame_is_dropped_alone(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mixed = json.dumps(
            [{"T": "subscription", "trades": ["AAPL"]}, json.loads(trade_frame("190.10"))[0]]
        )
        subject = await self.start(monkeypatch, [mixed])
        received = [batch async for batch in subject.messages()]
        assert [m["T"] for batch in received for m in batch] == ["t"]

    async def test_an_error_frame_raises_with_its_documented_category(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        subject = await self.start(monkeypatch, [trade_frame("190.10"), error_frame(406)])
        seen: list[Any] = []
        with pytest.raises(ProviderError) as excinfo:
            async for batch in subject.messages():
                seen.append(batch)
        assert len(seen) == 1  # the data before the error was delivered
        assert excinfo.value.category is ProviderErrorCategory.TRANSIENT and excinfo.value.retryable

    async def test_a_slow_client_error_is_retryable_and_a_symbol_limit_error_is_not(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for code, retryable in ((407, True), (405, False)):
            subject = await self.start(monkeypatch, [error_frame(code)])
            with pytest.raises(ProviderError) as excinfo:
                [batch async for batch in subject.messages()]
            assert excinfo.value.retryable is retryable

    async def test_a_malformed_frame_is_dropped_and_the_stream_carries_on(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        subject = await self.start(monkeypatch, ["not json", "[1, 2]", "42", trade_frame("190.10")])
        received = [batch async for batch in subject.messages()]
        assert len(received) == 1 and received[0][0]["p"] == "190.10"

    async def test_a_bare_object_frame_is_tolerated_as_one_message(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bare = json.dumps(json.loads(trade_frame("190.10"))[0])
        subject = await self.start(monkeypatch, [bare])
        received = [batch async for batch in subject.messages()]
        assert received[0][0]["p"] == "190.10"

    async def test_the_server_closing_the_socket_is_a_connection_error_for_the_manager(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        subject = await self.start(
            monkeypatch, [trade_frame("190.10")], close_with=ConnectionClosedError(None, None)
        )
        with pytest.raises(ConnectionError):
            [batch async for batch in subject.messages()]


class TestClose:
    async def test_close_closes_the_connection_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        connection = FakeConnection()
        patch_connect(monkeypatch, connection)
        subject = transport()
        await subject.connect()
        await subject.close()
        await subject.close()  # idempotent
        assert connection.closed and connection.close_calls == 1

    async def test_close_before_connect_is_a_no_op(self) -> None:
        await transport().close()


class TestSecrets:
    def test_repr_never_shows_the_keys(self) -> None:
        assert KEY_ID not in repr(transport()) and SECRET not in repr(transport())

    def test_attributes_are_not_exposed_in_the_default_string(self) -> None:
        assert KEY_ID not in str(transport()) and SECRET not in str(transport())

    @pytest.mark.parametrize(("key", "secret"), [("", SECRET), (KEY_ID, ""), (" ", " ")])
    def test_both_keys_are_required(self, key: str, secret: str) -> None:
        with pytest.raises(ValueError):
            AlpacaWsTransport(key, secret)

    def test_it_has_every_member_the_manager_protocol_asks_for(self) -> None:
        # MarketTransport is not runtime-checkable, so check each member's kind directly; mypy
        # checks the full signatures where the factory is handed to LiveManager below.
        subject = transport()
        for name in ("connect", "subscribe", "unsubscribe", "close"):
            assert inspect.iscoroutinefunction(getattr(subject, name)), name
        assert inspect.isasyncgenfunction(subject.messages)
        factory: Callable[[], MarketTransport] = transport
        assert factory() is not None


class RecordingSink:
    def __init__(self) -> None:
        self.events: list[ProviderEvent] = []
        self.gaps: list[GapNotice] = []
        self.states: list[ConnectionState] = []
        self.on_first_events: Any = None

    def on_events(self, events: list[ProviderEvent]) -> None:
        self.events.extend(events)
        if self.on_first_events is not None:
            self.on_first_events()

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


class TestThroughTheLiveManager:
    """The same transport the app builds, driven by the real manager and the real normalizer."""

    @staticmethod
    def build(
        connections: list[FakeConnection], monkeypatch: pytest.MonkeyPatch
    ) -> tuple[LiveManager, RecordingSink, list[FakeConnection]]:
        queue = list(connections)

        async def fake_connect(url: str, **kwargs: Any) -> object:
            return queue.pop(0)

        monkeypatch.setattr(module.websockets, "connect", fake_connect)
        sink, clock = RecordingSink(), Ticker()
        budget = SubscriptionBudget(provider_max=30, app_max=28)
        budget.want("AAPL", StreamPriority.ACTIVE_CHART)

        async def no_sleep(seconds: float) -> None:
            return None

        manager = LiveManager(
            transport_factory=lambda: transport(),
            normalizer=AlpacaNormalizer(lambda s: AAPL if s == "AAPL" else None, clock_ns=clock),
            budget=budget,
            sink=sink,
            clock_ns=clock,
            sleep=no_sleep,
            rng=lambda: 1.0,
        )
        return manager, sink, connections

    async def test_a_trade_flows_from_the_wire_to_a_canonical_event(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection(
            frames=[
                CONNECTED,
                AUTHENTICATED,
                json.dumps(
                    [{"T": "subscription", "trades": ["AAPL"], "quotes": [], "bars": ["AAPL"]}]
                ),
                trade_frame("190.10", "190.20"),
            ]
        )
        manager, sink, _ = self.build([connection], monkeypatch)
        sink.on_first_events = manager.stop
        await asyncio.wait_for(manager.run(), 5)
        assert [e.trade.price for e in sink.events if e.trade] == [
            Decimal("190.10"),
            Decimal("190.20"),
        ]
        trade = sink.events[0].trade
        assert trade is not None
        assert trade.provider_id == "alpaca" and trade.feed_id == "iex"
        assert trade.status is TradeStatus.ACTIVE and trade.instrument_id == AAPL
        sent = [m for m in connection.sent if m.get("action") == "subscribe"]
        assert sent == [{"action": "subscribe", "trades": ["AAPL"], "bars": ["AAPL"]}]
        assert connection.closed

    async def test_a_rejected_login_stops_the_manager_with_auth_failed_and_does_not_retry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = FakeConnection(frames=[CONNECTED, error_frame(402)])
        spare = FakeConnection()
        manager, sink, _ = self.build([first, spare], monkeypatch)
        await asyncio.wait_for(manager.run(), 5)
        assert ConnectionState.AUTH_FAILED in sink.states
        assert manager.status.reconnects == 0 and spare.sent == []  # never tried again

    async def test_a_connection_limit_error_is_retried_with_backoff(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        refused = FakeConnection(frames=[CONNECTED, error_frame(406)])
        good = FakeConnection(frames=[CONNECTED, AUTHENTICATED, trade_frame("190.10")])
        manager, sink, _ = self.build([refused, good], monkeypatch)
        sink.on_first_events = manager.stop
        await asyncio.wait_for(manager.run(), 5)
        assert len(sink.events) == 1
        assert ConnectionState.RECONNECTING in sink.states

    async def test_an_entitlement_error_disables_the_stream_instead_of_retrying(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first = FakeConnection(frames=[CONNECTED, AUTHENTICATED, error_frame(409)])
        spare = FakeConnection()
        manager, sink, _ = self.build([first, spare], monkeypatch)
        await asyncio.wait_for(manager.run(), 5)
        assert ConnectionState.DISABLED in sink.states and spare.sent == []
