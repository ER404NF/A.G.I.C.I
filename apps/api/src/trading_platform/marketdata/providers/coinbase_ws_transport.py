"""Real Coinbase Exchange public WebSocket transport (M4.19, M4.124).

The subscribe-message builder and sequence-gap detector
(``data_sources.providers.coinbase.websocket``) and the message parser/normalizer
(``marketdata.providers.messages.CoinbaseNormalizer``) were already built and unit-tested
against synthetic fixtures; what was missing — and all this module is — is the async socket
I/O loop that actually talks to ``wss://ws-feed.exchange.coinbase.com`` and satisfies
``marketdata.live_manager.MarketTransport`` so ``LiveManager`` can drive a real connection
exactly the way its tests already drive ``tests.fakes.fake_market_ws.FakeTransport``.

Public market data: no credentials, no account, nothing here is ever secret.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Mapping, Sequence

import websockets
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from trading_platform.data_sources.coinbase_gate import refuse_coinbase
from trading_platform.data_sources.providers.coinbase.websocket import (
    WS_URL,
    build_subscribe_message,
)
from trading_platform.marketdata.providers.errors import (
    ProviderError,
    ProviderErrorCategory,
    category_for_http_status,
)

logger = logging.getLogger(__name__)

PROVIDER_ID = "coinbase_exchange"
# M4.20: heartbeat, matches, ticker (level2/full is deferred unless order-book research needs it).
DEFAULT_CHANNELS: tuple[str, ...] = ("heartbeat", "matches", "ticker")


class CoinbaseWsTransport:
    """One connection's worth of state. ``LiveManager`` calls the factory that makes one of
    these fresh for every (re)connect attempt, same as it does with the scripted fake in tests.
    """

    def __init__(self, *, url: str = WS_URL, channels: Sequence[str] = DEFAULT_CHANNELS) -> None:
        self._url = url
        self._channels = tuple(channels)
        self._connection: ClientConnection | None = None

    async def connect(self) -> None:
        refuse_coinbase(self._url)
        try:
            self._connection = await websockets.connect(self._url, open_timeout=10)
        except InvalidStatus as exc:
            status = exc.response.status_code
            raise ProviderError(
                PROVIDER_ID,
                category_for_http_status(status),
                f"handshake rejected: HTTP {status}",
                http_status=status,
            ) from exc
        except InvalidHandshake as exc:
            raise ProviderError(
                PROVIDER_ID, ProviderErrorCategory.TRANSIENT, f"handshake failed: {exc}"
            ) from exc
        except (OSError, TimeoutError) as exc:
            raise ProviderError(
                PROVIDER_ID,
                ProviderErrorCategory.TRANSIENT,
                f"connect failed: {type(exc).__name__}",
            ) from exc

    async def subscribe(self, symbols: frozenset[str]) -> None:
        if symbols:
            await self._send(build_subscribe_message(sorted(symbols), list(self._channels)))

    async def unsubscribe(self, symbols: frozenset[str]) -> None:
        if symbols:
            await self._send(
                {
                    "type": "unsubscribe",
                    "product_ids": sorted(symbols),
                    "channels": list(self._channels),
                }
            )

    async def _send(self, message: Mapping[str, object]) -> None:
        if self._connection is None:
            raise RuntimeError("connect() must run before subscribe()/unsubscribe()")
        try:
            await self._connection.send(json.dumps(message))
        except ConnectionClosed as exc:
            raise ProviderError(
                PROVIDER_ID, ProviderErrorCategory.TRANSIENT, "send on a closed socket"
            ) from exc

    async def messages(self) -> AsyncIterator[Mapping[str, object]]:
        if self._connection is None:
            raise RuntimeError("connect() must run before messages()")
        try:
            async for raw in self._connection:
                try:
                    message = json.loads(raw)
                except ValueError:
                    logger.warning("coinbase ws: dropped a non-JSON frame")
                    continue
                if isinstance(message, Mapping):
                    yield message
                else:
                    logger.warning("coinbase ws: dropped a non-object frame")
        except ConnectionClosed as exc:
            raise ConnectionError("coinbase websocket closed") from exc

    async def close(self) -> None:
        if self._connection is not None:
            connection, self._connection = self._connection, None
            await connection.close()
