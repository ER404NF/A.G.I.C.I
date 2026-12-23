"""Coinbase real WebSocket transport (M4.19, M4.124). No network: ``websockets.connect`` is
monkeypatched to a fake connection, the same way ``test_coinbase_exchange.py`` fakes httpx."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from typing import Any

import pytest
from websockets.exceptions import ConnectionClosedError

from trading_platform.marketdata.providers import coinbase_ws_transport as module
from trading_platform.marketdata.providers.coinbase_ws_transport import CoinbaseWsTransport
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

pytestmark = pytest.mark.usefixtures("coinbase_on")


class FakeResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class FakeInvalidStatus(Exception):
    """Stands in for ``websockets.exceptions.InvalidStatus`` without a real handshake."""

    def __init__(self, status_code: int) -> None:
        self.response = FakeResponse(status_code)


class FakeConnection:
    def __init__(self, frames: Sequence[Any] = (), *, close_with: Exception | None = None) -> None:
        self._frames = list(frames)
        self._close_with = close_with
        self.sent: list[str] = []
        self.closed = False

    async def send(self, text: str) -> None:
        self.sent.append(text)

    def __aiter__(self) -> AsyncIterator[str]:
        return self._iter()

    async def _iter(self) -> AsyncIterator[str]:
        for frame in self._frames:
            yield frame
        if self._close_with is not None:
            raise self._close_with

    async def close(self) -> None:
        self.closed = True


def _patch_connect(monkeypatch: pytest.MonkeyPatch, result: object) -> list[str]:
    calls: list[str] = []

    async def fake_connect(url: str, **kwargs: object) -> object:
        calls.append(url)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(module.websockets, "connect", fake_connect)
    return calls


class TestConnect:
    async def test_connects_to_the_real_public_feed_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection()
        calls = _patch_connect(monkeypatch, connection)
        transport = CoinbaseWsTransport()
        await transport.connect()
        assert calls == ["wss://ws-feed.exchange.coinbase.com"]

    async def test_a_429_handshake_becomes_a_retryable_rate_limit_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(module, "InvalidStatus", FakeInvalidStatus)
        _patch_connect(monkeypatch, FakeInvalidStatus(429))
        transport = CoinbaseWsTransport()
        with pytest.raises(ProviderError) as excinfo:
            await transport.connect()
        assert excinfo.value.category is ProviderErrorCategory.RATE_LIMIT
        assert excinfo.value.retryable

    async def test_a_401_handshake_becomes_a_non_retryable_auth_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(module, "InvalidStatus", FakeInvalidStatus)
        _patch_connect(monkeypatch, FakeInvalidStatus(401))
        transport = CoinbaseWsTransport()
        with pytest.raises(ProviderError) as excinfo:
            await transport.connect()
        assert excinfo.value.category is ProviderErrorCategory.AUTH
        assert not excinfo.value.retryable

    async def test_a_dropped_tcp_connect_becomes_a_retryable_transient_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_connect(monkeypatch, ConnectionRefusedError())
        transport = CoinbaseWsTransport()
        with pytest.raises(ProviderError) as excinfo:
            await transport.connect()
        assert excinfo.value.category is ProviderErrorCategory.TRANSIENT
        assert excinfo.value.retryable


class TestSubscribeUnsubscribe:
    async def test_subscribe_sends_the_real_coinbase_subscribe_message(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection()
        _patch_connect(monkeypatch, connection)
        transport = CoinbaseWsTransport()
        await transport.connect()
        await transport.subscribe(frozenset({"BTC-USD"}))
        assert json.loads(connection.sent[0]) == {
            "type": "subscribe",
            "product_ids": ["BTC-USD"],
            "channels": ["heartbeat", "matches", "ticker"],
        }

    async def test_subscribing_to_nothing_sends_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection()
        _patch_connect(monkeypatch, connection)
        transport = CoinbaseWsTransport()
        await transport.connect()
        await transport.subscribe(frozenset())
        assert connection.sent == []

    async def test_unsubscribe_sends_an_unsubscribe_message(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection()
        _patch_connect(monkeypatch, connection)
        transport = CoinbaseWsTransport()
        await transport.connect()
        await transport.unsubscribe(frozenset({"BTC-USD", "ETH-USD"}))
        assert json.loads(connection.sent[0]) == {
            "type": "unsubscribe",
            "product_ids": ["BTC-USD", "ETH-USD"],
            "channels": ["heartbeat", "matches", "ticker"],
        }

    async def test_sending_on_a_closed_socket_is_a_retryable_transient_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection()

        async def fail_send(text: str) -> None:
            raise ConnectionClosedError(None, None)

        connection.send = fail_send  # type: ignore[method-assign]
        _patch_connect(monkeypatch, connection)
        transport = CoinbaseWsTransport()
        await transport.connect()
        with pytest.raises(ProviderError) as excinfo:
            await transport.subscribe(frozenset({"BTC-USD"}))
        assert excinfo.value.category is ProviderErrorCategory.TRANSIENT


class TestMessages:
    async def test_yields_decoded_json_objects_in_order(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection(
            frames=['{"type": "heartbeat"}', '{"type": "match", "sequence": 1}']
        )
        _patch_connect(monkeypatch, connection)
        transport = CoinbaseWsTransport()
        await transport.connect()
        received = [message async for message in transport.messages()]
        assert received == [{"type": "heartbeat"}, {"type": "match", "sequence": 1}]

    async def test_a_non_json_frame_is_dropped_and_the_stream_continues(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection(frames=["not json at all", '{"type": "heartbeat"}'])
        _patch_connect(monkeypatch, connection)
        transport = CoinbaseWsTransport()
        await transport.connect()
        received = [message async for message in transport.messages()]
        assert received == [{"type": "heartbeat"}]

    async def test_a_non_object_json_frame_is_dropped_and_the_stream_continues(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection(frames=["[1, 2, 3]", '{"type": "heartbeat"}'])
        _patch_connect(monkeypatch, connection)
        transport = CoinbaseWsTransport()
        await transport.connect()
        received = [message async for message in transport.messages()]
        assert received == [{"type": "heartbeat"}]

    async def test_the_provider_closing_the_socket_becomes_a_connection_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connection = FakeConnection(
            frames=['{"type": "heartbeat"}'], close_with=ConnectionClosedError(None, None)
        )
        _patch_connect(monkeypatch, connection)
        transport = CoinbaseWsTransport()
        await transport.connect()
        with pytest.raises(ConnectionError):
            [message async for message in transport.messages()]


class TestClose:
    async def test_close_closes_the_real_connection(self, monkeypatch: pytest.MonkeyPatch) -> None:
        connection = FakeConnection()
        _patch_connect(monkeypatch, connection)
        transport = CoinbaseWsTransport()
        await transport.connect()
        await transport.close()
        assert connection.closed is True

    async def test_close_before_connect_is_a_no_op(self) -> None:
        await CoinbaseWsTransport().close()  # must not raise

    async def test_close_is_idempotent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        connection = FakeConnection()
        _patch_connect(monkeypatch, connection)
        transport = CoinbaseWsTransport()
        await transport.connect()
        await transport.close()
        await transport.close()  # must not raise or close twice
