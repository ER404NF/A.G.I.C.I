"""Recent forex candles from Tiingo's REST service (ADR-0102), for the chart and for memory only.

From Tiingo's documentation, read 2026-12-23 (tiingo.com/documentation: forex 2.4.3, general
1.1.3 and 1.2.1; tiingo.com/about/pricing):

* ``GET https://api.tiingo.com/tiingo/fx/<ticker>/prices`` with ``startDate`` (YYYY-MM-DD, on or
  after) and ``resampleFreq`` ("# + (min/hour)", at least ``1min``; also ``1day``);
* the answer is a JSON list of ``{"date": "2019-07-01T05:30:00.000Z", "ticker", "open", "high",
  "low", "close"}``: no volume;
* the token goes in the header ``Authorization: Token <token>``, so it is never in a URL;
* the free plan allows 50 requests an hour (reset every hour) and 1000 a day.

NOT stated there, so handled and not assumed: whether ``date`` is the start of a candle (read as
the start; one that has not begun yet is dropped), and how many rows one answer may hold (an answer
that stops days ago is continued from where it stopped).

Never tried with a real token: the tests use a mock transport built from the documentation.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

import httpx

from trading_platform.data_sources.retry import parse_retry_after
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    MarketDataQuality,
    SessionKind,
)
from trading_platform.marketdata.models import NS_PER_SECOND, InvalidMarketDataError, MarketBar
from trading_platform.marketdata.providers.errors import (
    ProviderError,
    ProviderErrorCategory,
    category_for_http_status,
)
from trading_platform.marketdata.providers.tiingo_fx import FEED_ID, PROVIDER_ID, to_ticker
from trading_platform.marketdata.settlement import settlement_state

BASE_URL = "https://api.tiingo.com"
FREQUENCIES = {
    60: "1min",
    300: "5min",
    900: "15min",
    1800: "30min",
    3600: "1hour",
    86400: "1day",
}
MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 20_000
MAX_PAGES = 3
STOPPED_EARLY_DAYS = 4  # longer than a weekend with a holiday next to it
_TIMEOUT = httpx.Timeout(10.0)


def _error(category: ProviderErrorCategory, message: str) -> ProviderError:
    return ProviderError(PROVIDER_ID, category, message)


class TiingoFxHistory:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def fetch(
        self,
        token: str,
        *,
        instrument_id: uuid.UUID,
        symbol: str,
        timeframe_seconds: int,
        start: date,
        now: datetime,
        may_request: Callable[[], None],
    ) -> list[MarketBar]:
        """Oldest first. ``may_request`` is asked before every request and raises to refuse it."""

        found: dict[int, MarketBar] = {}
        async with httpx.AsyncClient(
            base_url=BASE_URL, transport=self._transport, timeout=_TIMEOUT, follow_redirects=False
        ) as client:
            for _ in range(MAX_PAGES):
                may_request()
                body = await self._get(client, token, symbol, timeframe_seconds, start)
                page = self._bars(body, instrument_id, symbol, timeframe_seconds, now)
                found.update({bar.bar_start_ns: bar for bar in page})
                if not page:
                    break
                last = datetime.fromtimestamp(page[-1].bar_start_ns // NS_PER_SECOND, UTC).date()
                if (now.date() - last).days <= STOPPED_EARLY_DAYS or last <= start:
                    break
                start = last
        return [found[key] for key in sorted(found)]

    async def _get(
        self, client: httpx.AsyncClient, token: str, symbol: str, timeframe: int, start: date
    ) -> bytes:
        try:
            async with client.stream(
                "GET",
                f"/tiingo/fx/{to_ticker(symbol)}/prices",
                params={"startDate": start.isoformat(), "resampleFreq": FREQUENCIES[timeframe]},
                headers={"Authorization": f"Token {token}", "Accept": "application/json"},
            ) as response:
                if response.status_code != 200:
                    raise ProviderError(
                        PROVIDER_ID,
                        category_for_http_status(response.status_code),
                        f"HTTP {response.status_code}",
                        http_status=response.status_code,
                        retry_after_seconds=parse_retry_after(response.headers),
                    )
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:
                        raise _error(ProviderErrorCategory.UNKNOWN, "the answer is too large")
                return bytes(body)
        except httpx.HTTPError as exc:  # the class name only: a message could carry the address
            raise _error(ProviderErrorCategory.TRANSIENT, type(exc).__name__) from None

    def _bars(
        self, body: bytes, instrument_id: uuid.UUID, symbol: str, timeframe: int, now: datetime
    ) -> list[MarketBar]:
        try:
            rows = json.loads(body, parse_float=Decimal)
        except ValueError:
            rows = None
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            # what it said is not repeated: it is neither prices nor ours to log
            raise _error(ProviderErrorCategory.UNKNOWN, "the answer is not a list of candles")
        now_ns = int(now.timestamp()) * NS_PER_SECOND
        bars: list[MarketBar] = []
        for row in rows:
            bar = _bar(row, instrument_id, to_ticker(symbol), timeframe, now_ns)
            if bar is not None:
                bars.append(bar)
        if rows and not bars:
            raise _error(ProviderErrorCategory.UNKNOWN, "no candle in the answer could be read")
        return sorted(bars, key=lambda bar: bar.bar_start_ns)


def _bar(
    row: object, instrument_id: uuid.UUID, ticker: str, timeframe: int, now_ns: int
) -> MarketBar | None:
    """None for a row that is not a sound candle: it is left out, never repaired."""

    if not isinstance(row, dict) or row.get("ticker") != ticker:
        return None
    try:
        moment = datetime.fromisoformat(str(row["date"]))
        if moment.tzinfo is None:
            return None
        start = int(moment.timestamp()) * NS_PER_SECOND
        if start > now_ns:
            return None
        end = start + timeframe * NS_PER_SECOND
        prices = [Decimal(str(row[name])) for name in ("open", "high", "low", "close")]
        if any(price <= 0 for price in prices):
            return None
        return MarketBar(
            instrument_id=instrument_id,
            provider_id=PROVIDER_ID,
            feed_id=FEED_ID,
            quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
            timeframe_seconds=timeframe,
            bar_start_ns=start,
            bar_end_ns=end,
            open=prices[0],
            high=prices[1],
            low=prices[2],
            close=prices[3],
            volume=Decimal(0),
            vwap=None,
            trade_count=None,
            adjustment_mode=AdjustmentMode.RAW,
            aggregation_origin=AggregationOrigin.PROVIDER_NATIVE,
            session_kind=SessionKind.CONTINUOUS_24_7,
            revision=1,
            settlement_state=settlement_state(end, now_ns),
            received_at_ns=now_ns,
            last_observed_at_ns=now_ns,
        )
    except (KeyError, ValueError, InvalidOperation, InvalidMarketDataError):
        return None
