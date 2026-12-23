"""Real Alpaca market-data WebSocket transport, Basic (IEX) plan (M4.9-M4.12, M4.124; 04-01).

Built from Alpaca's own documentation, read on 2026-11-05 (docs.alpaca.markets, "WebSocket
Stream"):

* URL ``wss://stream.data.alpaca.markets/{version}/{feed}``: ``/v2/iex`` for the Basic plan;
  the always-on test stream is ``/v2/test`` with the symbol ``FAKEPACA``;
* on connect the server sends ``[{"T":"success","msg":"connected"}]``; authentication is a
  message ``{"action":"auth","key":...,"secret":...}`` that must arrive within 10 seconds and
  is answered by ``[{"T":"success","msg":"authenticated"}]``;
* ``{"action":"subscribe","trades":[...],"quotes":[...],"bars":[...]}`` and ``unsubscribe``
  change the session's set; every answer is a ``subscription`` message listing the WHOLE
  current set;
* every frame is a JSON array; control messages (``success``, ``error``, ``subscription``)
  come alone, data points may arrive several to a frame;
* errors: 400 invalid syntax, 401 not authenticated, 402 auth failed, 403 already
  authenticated, 404 auth timeout, 405 symbol limit exceeded, 406 connection limit exceeded,
  407 slow client, 409 insufficient subscription, 410 invalid subscribe action for this feed,
  500 internal error.

The Basic plan allows ONE connection and 30 symbols: a 406 therefore usually means a previous
connection of ours has not been released yet, which the manager's backoff handles as transient.

This class satisfies ``marketdata.live_manager.MarketTransport`` exactly as
``CoinbaseWsTransport`` does. The keys are held in memory only, sent once in the auth message,
and never logged or put in an error. It has not been run against the real service (that needs
the owner's keys, OWNER-ACTIONS 2); the frames above are exercised through a scripted server in
the tests.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import websockets
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from trading_platform.data_sources.providers.alpaca.websocket import WS_URL
from trading_platform.marketdata.providers.errors import (
    ProviderError,
    ProviderErrorCategory,
    category_for_http_status,
)

logger = logging.getLogger(__name__)
# At debug level the websocket library logs whole frames: the login and every price. Never here.
_WIRE = logging.getLogger(f"{__name__}.wire")
_WIRE.setLevel(logging.INFO)

PROVIDER_ID = "alpaca"
DEFAULT_CHANNELS: tuple[str, ...] = ("trades", "bars")
AUTH_TIMEOUT_SECONDS = 10.0  # the documented limit

#: documented error code -> (how the manager should treat it, the documented meaning)
_DOCUMENTED_ERRORS: dict[int, tuple[ProviderErrorCategory, str]] = {
    400: (ProviderErrorCategory.INVALID_REQUEST, "invalid syntax"),
    401: (ProviderErrorCategory.AUTH, "not authenticated"),
    402: (ProviderErrorCategory.AUTH, "auth failed"),
    403: (ProviderErrorCategory.INVALID_REQUEST, "already authenticated"),
    404: (ProviderErrorCategory.TRANSIENT, "auth timeout"),
    405: (ProviderErrorCategory.INVALID_REQUEST, "symbol limit exceeded"),
    406: (ProviderErrorCategory.TRANSIENT, "connection limit exceeded"),
    407: (ProviderErrorCategory.TRANSIENT, "slow client"),
    409: (ProviderErrorCategory.ENTITLEMENT, "insufficient subscription"),
    410: (ProviderErrorCategory.INVALID_REQUEST, "invalid subscribe action for this feed"),
    500: (ProviderErrorCategory.TRANSIENT, "internal error"),
}


def error_from_control(message: Mapping[str, Any]) -> ProviderError:
    """A documented ``{"T":"error","code":N,"msg":...}`` as a ProviderError.

    The text of the error is OURS, from the table of documented meanings: the server's free-text
    ``msg`` is never copied into an error, a log line or the manager's status, so nothing the
    server sends back (it could echo what it was given) can carry a key out of this process.
    """

    code = message.get("code")
    if isinstance(code, int) and code in _DOCUMENTED_ERRORS:  # True is 1: not a documented code
        category, meaning = _DOCUMENTED_ERRORS[code]
        return ProviderError(PROVIDER_ID, category, f"stream error {code}: {meaning}")
    return ProviderError(
        PROVIDER_ID, ProviderErrorCategory.UNKNOWN, "stream error with an undocumented code"
    )


class AlpacaWsTransport:
    """One connection's worth of state; the manager makes a fresh one for every (re)connect."""

    def __init__(
        self,
        api_key_id: str,
        api_secret_key: str,
        *,
        url: str = WS_URL,
        channels: Sequence[str] = DEFAULT_CHANNELS,
    ) -> None:
        if not api_key_id.strip() or not api_secret_key.strip():
            raise ValueError("Alpaca needs both a key id and a secret key")
        self._key = api_key_id
        self._secret = api_secret_key
        self._url = url
        self._channels = tuple(channels)
        self._connection: ClientConnection | None = None

    def __repr__(self) -> str:  # never show the keys
        return f"AlpacaWsTransport(url={self._url!r}, channels={self._channels!r})"

    async def connect(self) -> None:
        try:
            self._connection = await websockets.connect(self._url, open_timeout=10, logger=_WIRE)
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
        await self._expect("connected")
        await self._send({"action": "auth", "key": self._key, "secret": self._secret})
        await self._expect("authenticated")

    async def _expect(self, wanted: str) -> None:
        """Read the one control frame the protocol promises next and check it."""

        connection = self._need_connection()
        try:
            raw = await asyncio.wait_for(connection.recv(), AUTH_TIMEOUT_SECONDS)
        except TimeoutError as exc:
            raise ProviderError(
                PROVIDER_ID, ProviderErrorCategory.TRANSIENT, f"no {wanted!r} from the server"
            ) from exc
        except ConnectionClosed as exc:
            raise ProviderError(
                PROVIDER_ID, ProviderErrorCategory.TRANSIENT, "the server closed during login"
            ) from exc
        frame = self._decode(raw)
        for message in frame:
            if message.get("T") == "error":
                raise error_from_control(message)
            if message.get("T") == "success" and message.get("msg") == wanted:
                return
        raise ProviderError(
            PROVIDER_ID, ProviderErrorCategory.SCHEMA, f"expected a {wanted!r} message"
        )

    @staticmethod
    def _decode(raw: str | bytes) -> list[Mapping[str, Any]]:
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise ProviderError(
                PROVIDER_ID, ProviderErrorCategory.PARSE, "a frame is not JSON"
            ) from exc
        if isinstance(parsed, Mapping):
            parsed = [parsed]
        if not isinstance(parsed, list) or not all(isinstance(m, Mapping) for m in parsed):
            raise ProviderError(
                PROVIDER_ID, ProviderErrorCategory.SCHEMA, "a frame is not an array"
            )
        return parsed

    def _need_connection(self) -> ClientConnection:
        if self._connection is None:
            raise RuntimeError("connect() must run first")
        return self._connection

    async def subscribe(self, symbols: frozenset[str]) -> None:
        if symbols:
            await self._send(self._change("subscribe", symbols))

    async def unsubscribe(self, symbols: frozenset[str]) -> None:
        if symbols:
            await self._send(self._change("unsubscribe", symbols))

    def _change(self, action: str, symbols: frozenset[str]) -> dict[str, object]:
        message: dict[str, object] = {"action": action}
        for channel in self._channels:
            message[channel] = sorted(symbols)
        return message

    async def _send(self, message: Mapping[str, object]) -> None:
        connection = self._need_connection()
        try:
            await connection.send(json.dumps(message))
        except ConnectionClosed as exc:
            raise ProviderError(
                PROVIDER_ID, ProviderErrorCategory.TRANSIENT, "send on a closed socket"
            ) from exc

    async def messages(self) -> AsyncIterator[Mapping[str, Any] | Sequence[Mapping[str, Any]]]:
        connection = self._need_connection()
        try:
            async for raw in connection:
                try:
                    frame = self._decode(raw)
                except ProviderError:
                    logger.warning("alpaca ws: dropped a malformed frame")
                    continue
                data: list[Mapping[str, Any]] = []
                for message in frame:
                    kind = message.get("T")
                    if kind == "error":
                        raise error_from_control(message)
                    if kind in ("success", "subscription"):
                        continue  # control: the manager tracks its own desired set
                    data.append(message)
                if data:
                    yield data
        except ConnectionClosed as exc:
            raise ConnectionError("alpaca websocket closed") from exc

    async def close(self) -> None:
        if self._connection is not None:
            connection, self._connection = self._connection, None
            await connection.close()
