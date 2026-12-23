"""Coinbase Exchange public REST candles adapter (M4.19, M4.22-M4.23, M4.86, M4.94, M4.139).

Public market data: no credentials, no account. Only candles are implemented; streaming and the
latest snapshot are NOT (the adapter says so instead of pretending), so ``capabilities`` lists no
realtime channels.

Rules honoured here:
* at most 300 candles per request; a longer range is split into windows (M4.22-M4.23);
* Coinbase returns ``[time, low, high, open, close, volume]``, newest first, and omits buckets with
  no trades: an absent bucket is NEVER filled with a fake zero-volume candle (M4.22, M4.139);
* a bar that breaks its OHLC invariants is rejected and counted, never clamped (M4.39);
* every window is filtered to its own ``[start, end)`` and de-duplicated, so a boundary bucket the
  provider repeats cannot double-count;
* the provider's rate signals (429 / Retry-After) become RATE_LIMIT errors the caller backs off on.

``limits`` for this provider come from Coinbase's documentation (read 2026-11-03) and the adapter
was run against the live public service (see ``limits.py``, ``provenance``).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from trading_platform.data_sources.coinbase_gate import refuse_coinbase
from trading_platform.data_sources.metrics import (
    DEFAULT_METRICS,
    DataMetrics,
    error_type_for_status,
)
from trading_platform.marketdata.chunking import ProviderChunk, plan_chunks
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    MarketDataQuality,
    SessionKind,
)
from trading_platform.marketdata.models import (
    NS_PER_SECOND,
    InvalidMarketDataError,
    MarketBar,
)
from trading_platform.marketdata.providers.contracts import (
    BarFetchRequest,
    BarFetchResult,
    LatestRequest,
    LatestResult,
    ProviderEvent,
    ProviderHealth,
    ProviderMarketCapabilities,
    RawResponse,
    SubscriptionSet,
    assert_bar_request_supported,
)
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.settlement import settlement_state

PROVIDER_ID = "coinbase_exchange"
FEED_ID = "public_rest"
BASE_URL = "https://api.exchange.coinbase.com"
MAX_CANDLES = 300
GRANULARITIES = frozenset({60, 300, 900, 3600, 21600, 86400})
DEFAULT_TIMEOUT_SECONDS = 15.0
# Coinbase product ids look like BTC-USD. Anything else never reaches the URL.
_PRODUCT = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-")

CAPABILITIES = ProviderMarketCapabilities(
    historical_bar_timeframes=GRANULARITIES,
    realtime_channels=frozenset(),
    latest_snapshot=False,
    trades=False,
    quotes=False,
    corporate_actions=False,
    reference_series=False,
    max_live_symbols=None,
    historical_lookback=None,
    quality=MarketDataQuality.EXCHANGE_PUBLIC_LIVE,
)


def _error(category: ProviderErrorCategory, message: str, **extra: Any) -> ProviderError:
    return ProviderError(PROVIDER_ID, category, message, **extra)


def _iso(ns: int) -> str:
    return datetime.fromtimestamp(ns / NS_PER_SECOND, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _decimal(value: object, name: str) -> Decimal:
    # Coinbase sends JSON numbers; go through text so the reported digits are kept exactly
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise InvalidMarketDataError(f"{name} is not a number: {value!r}") from exc


class CoinbaseExchangeProvider:
    provider_id = PROVIDER_ID
    capabilities = CAPABILITIES

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        clock_ns: Callable[[], int] = time.time_ns,
        settle_after_seconds: int = 90,
        metrics: DataMetrics | None = None,
    ) -> None:
        self._metrics = metrics if metrics is not None else DEFAULT_METRICS
        if client is None:
            refuse_coinbase(BASE_URL)
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=BASE_URL,
            timeout=DEFAULT_TIMEOUT_SECONDS,
            headers={"User-Agent": "trading-platform-research/0.1", "Accept": "application/json"},
        )
        self._clock_ns = clock_ns
        self._settle_after = settle_after_seconds

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    # -- planning -------------------------------------------------------------------------------
    @staticmethod
    def plan_chunks(request: BarFetchRequest) -> list[ProviderChunk]:
        """M4.86: every adapter states its own per-request limit."""

        return plan_chunks(request.start_ns, request.end_ns, request.timeframe_seconds, MAX_CANDLES)

    # -- bars -----------------------------------------------------------------------------------
    async def fetch_bars(self, request: BarFetchRequest) -> BarFetchResult:
        assert_bar_request_supported(PROVIDER_ID, CAPABILITIES, request)
        if request.adjustment_mode is not AdjustmentMode.RAW:
            raise _error(
                ProviderErrorCategory.INVALID_REQUEST, "crypto bars have no adjustment modes"
            )
        product = request.provider_symbol.upper()
        if not product or not set(product) <= _PRODUCT:
            raise _error(ProviderErrorCategory.INVALID_REQUEST, "not a Coinbase product id")

        bars: dict[int, MarketBar] = {}
        raw: list[RawResponse] = []
        rejected = 0
        chunks = self.plan_chunks(request)
        for chunk in chunks:
            rows, answer = await self._candles(product, request.timeframe_seconds, chunk)
            raw.append(answer)
            for row in rows:
                try:
                    bar = self._bar(request, row, chunk)
                except InvalidMarketDataError:
                    rejected += 1  # quarantined, never repaired (M4.39)
                    continue
                if bar is not None and request.start_ns <= bar.bar_start_ns < request.end_ns:
                    bars[bar.bar_start_ns] = bar  # a repeated boundary bucket is one bar
        warnings = (
            (f"{rejected} candle(s) broke OHLC invariants and were rejected, not repaired",)
            if rejected
            else ()
        )
        return BarFetchResult(
            bars=[bars[key] for key in sorted(bars)],
            request_count=len(chunks),
            warnings=warnings,
            raw=tuple(raw),
        )

    async def _candles(
        self, product: str, granularity: int, chunk: ProviderChunk
    ) -> tuple[list[list[Any]], RawResponse]:
        # the end parameter is treated as inclusive by the provider: stop one second short so the
        # next window's first bucket is not fetched twice
        params = {
            "granularity": str(granularity),
            "start": _iso(chunk.start_ns),
            "end": _iso(chunk.end_ns - NS_PER_SECOND),
        }
        started = time.monotonic()
        try:
            response = await self._client.get(f"/products/{product}/candles", params=params)
        except httpx.TimeoutException as exc:
            self._record(started, "transport_error", "timeout")
            raise _error(ProviderErrorCategory.TRANSIENT, "request timed out") from exc
        except httpx.HTTPError as exc:
            self._record(started, "transport_error", "network")
            raise _error(
                ProviderErrorCategory.TRANSIENT, f"network error: {type(exc).__name__}"
            ) from exc
        self._record(started, response.status_code)
        self._raise_for_status(response)
        try:
            # numbers become Decimal at parse time, so no float ever stands between the provider's
            # digits and the stored value (M4.35)
            payload = response.json(parse_float=Decimal)
        except ValueError as exc:
            raise _error(ProviderErrorCategory.PARSE, "the response is not JSON") from exc
        if not isinstance(payload, list) or not all(
            isinstance(row, list) and len(row) >= 6 for row in payload
        ):
            raise _error(ProviderErrorCategory.SCHEMA, "unexpected candle response shape")
        return payload, RawResponse(
            request={
                "method": "GET",
                "host": BASE_URL,
                "path": f"/products/{product}/candles",
                **params,
            },
            status=response.status_code,
            body=response.content,
        )

    def _record(self, started: float, status: int | str, error_type: str | None = None) -> None:
        """M0.47: one request, by status; never the URL (the product id is not a label)."""

        self._metrics.request(PROVIDER_ID, status, (time.monotonic() - started) * 1000.0)
        if isinstance(status, int) and status < 400:
            self._metrics.success(PROVIDER_ID)
        else:
            self._metrics.error(
                PROVIDER_ID,
                error_type or error_type_for_status(status if isinstance(status, int) else 0),
            )

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        status = response.status_code
        if status < 400:
            return
        retry_after: float | None = None
        try:
            retry_after = float(response.headers.get("retry-after", ""))
        except ValueError:
            retry_after = None
        detail = f"HTTP {status}"
        if status == 429:
            raise _error(
                ProviderErrorCategory.RATE_LIMIT,
                detail,
                http_status=status,
                retry_after_seconds=retry_after,
            )
        if status == 404:
            raise _error(ProviderErrorCategory.NOT_FOUND, "unknown product", http_status=status)
        if status in (401, 403):
            raise _error(ProviderErrorCategory.AUTH, detail, http_status=status)
        if 400 <= status < 500:
            raise _error(ProviderErrorCategory.INVALID_REQUEST, detail, http_status=status)
        raise _error(
            ProviderErrorCategory.TRANSIENT,
            detail,
            http_status=status,
            retry_after_seconds=retry_after,
        )

    def _bar(
        self, request: BarFetchRequest, row: list[Any], chunk: ProviderChunk
    ) -> MarketBar | None:
        start_s = row[0]
        if isinstance(start_s, bool) or not isinstance(start_s, int):
            raise InvalidMarketDataError("candle time is not a whole number of seconds")
        start_ns = start_s * NS_PER_SECOND
        if not chunk.start_ns <= start_ns < chunk.end_ns:
            return None  # outside this window: another window owns it
        timeframe = request.timeframe_seconds
        end_ns = start_ns + timeframe * NS_PER_SECOND
        now = self._clock_ns()
        return MarketBar(
            instrument_id=request.instrument_id
            if isinstance(request.instrument_id, uuid.UUID)
            else uuid.UUID(str(request.instrument_id)),
            provider_id=PROVIDER_ID,
            feed_id=FEED_ID,
            quality=MarketDataQuality.EXCHANGE_PUBLIC_LIVE,
            timeframe_seconds=timeframe,
            bar_start_ns=start_ns,
            bar_end_ns=end_ns,
            # Coinbase order: [time, low, high, open, close, volume]
            open=_decimal(row[3], "open"),
            high=_decimal(row[2], "high"),
            low=_decimal(row[1], "low"),
            close=_decimal(row[4], "close"),
            volume=_decimal(row[5], "volume"),
            vwap=None,
            trade_count=None,
            adjustment_mode=AdjustmentMode.RAW,
            aggregation_origin=AggregationOrigin.PROVIDER_NATIVE,
            session_kind=SessionKind.CONTINUOUS_24_7,
            revision=1,
            settlement_state=settlement_state(end_ns, now, settle_after_seconds=self._settle_after),
            received_at_ns=now,
            last_observed_at_ns=now,
        )

    # -- not implemented, said plainly -----------------------------------------------------------
    async def fetch_latest(self, request: LatestRequest) -> LatestResult:
        raise _error(ProviderErrorCategory.INVALID_REQUEST, "latest snapshots are not implemented")

    async def stream(self, subscriptions: SubscriptionSet) -> AsyncIterator[ProviderEvent]:
        raise _error(ProviderErrorCategory.INVALID_REQUEST, "streaming is not implemented")
        yield ProviderEvent()  # pragma: no cover - makes this an async generator

    async def health(self) -> ProviderHealth:
        checked = self._clock_ns()
        try:
            response = await self._client.get("/time")
        except httpx.HTTPError as exc:
            return ProviderHealth(False, f"unreachable: {type(exc).__name__}", checked)
        return ProviderHealth(response.status_code == 200, f"HTTP {response.status_code}", checked)
