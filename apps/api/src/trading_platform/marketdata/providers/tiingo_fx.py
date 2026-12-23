"""Tiingo forex top-of-book over a websocket (ADR-0102).

Message shapes, from Tiingo's documentation (websockets/forex and general/connecting), read
2026-12-13; the ``subscribe`` envelope matches two independent client libraries. The live service
has NOT been called from this project yet (it needs the owner's token).

* send: ``{"eventName": "subscribe", "authorization": <token>,
  "eventData": {"thresholdLevel": 4, "tickers": ["eurusd"]}}``
* quote: ``{"service": "fx", "messageType": "A", "data": ["Q", ticker, iso_time, bidSize,
  bidPrice, midPrice, askSize, askPrice]}``
* ``messageType`` ``I`` (info, carries ``data.subscriptionId``), ``H`` (heartbeat, every 30 s),
  ``E`` (error, with ``response.code``).

Pairs are ``EUR/USD`` in this platform and ``eurusd`` at Tiingo.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import websockets
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from trading_platform.marketdata.enums import MarketDataQuality
from trading_platform.marketdata.models import MarketQuote
from trading_platform.marketdata.providers.contracts import ProviderEvent
from trading_platform.marketdata.providers.errors import (
    ProviderError,
    ProviderErrorCategory,
    category_for_http_status,
)
from trading_platform.marketdata.providers.messages import InstrumentLookup, NormalizeOutcome

logger = logging.getLogger(__name__)
# At debug level the websocket library logs whole frames: the login and every price. Never here.
_WIRE = logging.getLogger(f"{__name__}.wire")
_WIRE.setLevel(logging.INFO)

PROVIDER_ID = "tiingo"
FEED_ID = "fx"
WS_URL = "wss://api.tiingo.com/fx"
THRESHOLD_LEVEL = 4  # "FX Interbank", the feed Tiingo recommends
# Tiingo's heartbeat is 30 s apart, so the default 30 s liveness window would be too tight.
STALE_AFTER_SECONDS = 75.0


def to_ticker(symbol: str) -> str:
    return symbol.replace("/", "").lower()


def to_symbol(ticker: str) -> str:
    text = ticker.upper()
    return f"{text[:3]}/{text[3:]}"


class TiingoFxTransport:
    def __init__(self, token: str, *, url: str = WS_URL) -> None:
        self._token = token
        self._url = url
        self._connection: ClientConnection | None = None
        self._subscription_id: int | None = None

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
        except (InvalidHandshake, OSError, TimeoutError) as exc:
            raise ProviderError(
                PROVIDER_ID,
                ProviderErrorCategory.TRANSIENT,
                f"connect failed: {type(exc).__name__}",
            ) from exc

    async def subscribe(self, symbols: frozenset[str]) -> None:
        if symbols:
            await self._send(
                "subscribe",
                {
                    "thresholdLevel": THRESHOLD_LEVEL,
                    "tickers": sorted(to_ticker(s) for s in symbols),
                },
            )

    async def unsubscribe(self, symbols: frozenset[str]) -> None:
        if symbols:
            data: dict[str, object] = {"tickers": sorted(to_ticker(s) for s in symbols)}
            if self._subscription_id is not None:
                data["subscriptionId"] = self._subscription_id
            await self._send("unsubscribe", data)

    async def _send(self, event: str, data: Mapping[str, object]) -> None:
        if self._connection is None:
            raise RuntimeError("connect() must run before subscribe()/unsubscribe()")
        # the message carries the token: it is never logged
        message = {"eventName": event, "authorization": self._token, "eventData": data}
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
                    message = json.loads(raw, parse_float=Decimal)
                except ValueError:
                    logger.warning("tiingo ws: dropped a non-JSON frame")
                    continue
                if not isinstance(message, Mapping):
                    logger.warning("tiingo ws: dropped a non-object frame")
                    continue
                if message.get("messageType") == "I":
                    data = message.get("data")
                    if isinstance(data, Mapping) and isinstance(data.get("subscriptionId"), int):
                        self._subscription_id = data["subscriptionId"]
                yield message
        except ConnectionClosed as exc:
            raise ConnectionError("tiingo websocket closed") from exc

    async def close(self) -> None:
        if self._connection is not None:
            connection, self._connection = self._connection, None
            await connection.close()


def _number(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise InvalidOperation("boolean is not a price")
    return Decimal(str(value))


def _time_ns(text: str) -> int:
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise ValueError("time without a zone")
    return int(moment.timestamp()) * 1_000_000_000 + moment.microsecond * 1_000


class TiingoFxNormalizer:
    def __init__(self, lookup: InstrumentLookup, *, clock_ns: Callable[[], int]) -> None:
        self._lookup = lookup
        self._clock = clock_ns

    def normalize(self, message: Mapping[str, Any], *, received_at_ns: int) -> NormalizeOutcome:
        outcome = NormalizeOutcome()
        kind = message.get("messageType")
        if kind == "H":
            outcome.events.append(ProviderEvent(control="heartbeat"))
            return outcome
        if kind == "E":
            response = message.get("response")
            code = response.get("code") if isinstance(response, Mapping) else None
            category = (
                category_for_http_status(code)
                if isinstance(code, int)
                else ProviderErrorCategory.TRANSIENT
            )
            raise ProviderError(PROVIDER_ID, category, f"tiingo error {code}")
        if kind != "A":
            outcome.skipped.append(f"unhandled message type {kind!r}")
            return outcome

        data = message.get("data")
        if not isinstance(data, list) or len(data) < 8 or data[0] != "Q":
            raise ProviderError(PROVIDER_ID, ProviderErrorCategory.SCHEMA, "unexpected quote shape")
        symbol = to_symbol(str(data[1]))
        instrument_id = self._lookup(symbol)
        if instrument_id is None:
            outcome.skipped.append(f"unmapped pair {symbol!r}")
            return outcome
        try:
            quote = MarketQuote(
                instrument_id=instrument_id,
                provider_id=PROVIDER_ID,
                feed_id=FEED_ID,
                quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
                bid_price=_number(data[4]),
                bid_size=_number(data[3]),
                bid_venue=None,
                ask_price=_number(data[7]),
                ask_size=_number(data[6]),
                ask_venue=None,
                conditions=(),
                provider_sequence=None,
                event_time_ns=_time_ns(str(data[2])),
                received_at_ns=received_at_ns,
                normalized_at_ns=self._clock(),
            )
        except (ValueError, InvalidOperation) as exc:
            raise ProviderError(
                PROVIDER_ID, ProviderErrorCategory.PARSE, "unreadable quote"
            ) from exc
        outcome.events.append(ProviderEvent(quote=quote))
        return outcome
