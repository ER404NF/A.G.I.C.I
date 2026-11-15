"""Alpaca Market Data REST history adapter, Basic (IEX) plan (M4.1, M4.9-M4.11, M4.86; 04-01).

Built from Alpaca's own documentation, read on 2026-11-05 (docs.alpaca.markets, "Historical
bars", "About Market Data API"): ``GET https://data.alpaca.markets/v2/stocks/bars`` with
``symbols``, ``timeframe`` (``1Min`` ... ``59Min``, ``1Hour`` ... ``23Hour``, ``1Day``),
``start`` / ``end`` (RFC 3339, BOTH INCLUSIVE), ``limit`` (1-10000), ``adjustment`` (``raw``,
``split``, ``dividend``, ``spin-off``, ``all``), ``feed`` (``sip`` is the DEFAULT, so ``iex``
is always sent), ``sort``, ``page_token``; the answer is
``{"bars": {SYMBOL: [{t, o, h, l, c, v, n, vw}]}, "next_page_token": str | null}``.
Authentication is the ``APCA-API-KEY-ID`` / ``APCA-API-SECRET-KEY`` header pair; 400 means a
bad parameter, 401 missing or invalid keys, 403 forbidden, 429 over the limit (the
``X-RateLimit-*`` headers).

Rules honoured here:

* the Basic plan serves IEX only and withholds the newest 15 minutes: both are stated, never
  hidden;
* a bar is never filled in: a minute with no trades is simply absent from the response;
* a bar that breaks its OHLC invariants is rejected and counted, never clamped (M4.39);
* intraday bars carry the session the exchange calendar assigns to their start (pre-market,
  regular, after-market); with no calendar the session is UNKNOWN rather than guessed (M4.11);
* daily bars are stored as REGULAR with a warning on every result: the documentation does not
  say which hours a daily aggregate covers, so that is an assumption, written next to the data;
* credentials are read by the caller and never appear in a URL, a log line or an error message.

Never called against the real service from this build: it needs the owner's keys
(OWNER-ACTIONS 2); it is exercised against recorded-shape fixtures through a mock transport.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from trading_platform.data_sources.metrics import (
    DEFAULT_METRICS,
    DataMetrics,
    error_type_for_status,
)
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

PROVIDER_ID = "alpaca"
FEED_ID = "iex"
BASE_URL = "https://data.alpaca.markets"
MAX_PAGE_SIZE = 10_000  # `limit` ceiling in the documentation
MAX_PAGES_PER_REQUEST = 200  # a loop guard: 200 pages of 10,000 bars is far beyond any request here
DEFAULT_TIMEOUT_SECONDS = 20.0
# Basic plan, "Historical data limitation": the latest 15 minutes (docs, About Market Data API)
RESTRICTED_WINDOW_NS = 15 * 60 * NS_PER_SECOND

#: the project's timeframes (seconds) and the documented `timeframe` spelling for each
TIMEFRAMES: dict[int, str] = {
    60: "1Min",
    300: "5Min",
    900: "15Min",
    1800: "30Min",
    3600: "1Hour",
    14400: "4Hour",
    86400: "1Day",
}
#: our adjustment modes and the documented `adjustment` values
ADJUSTMENTS: dict[AdjustmentMode, str] = {
    AdjustmentMode.RAW: "raw",
    AdjustmentMode.SPLIT_ADJUSTED: "split",
    AdjustmentMode.DIVIDEND_ADJUSTED: "dividend",
    AdjustmentMode.SPINOFF_ADJUSTED: "spin-off",
    AdjustmentMode.ALL_PROVIDER_ADJUSTED: "all",
}
DAILY_WARNING = (
    "Alpaca daily bars are stored as REGULAR: its documentation does not say which hours a daily "
    "aggregate covers, so this is an assumption"
)

CAPABILITIES = ProviderMarketCapabilities(
    historical_bar_timeframes=frozenset(TIMEFRAMES),
    realtime_channels=frozenset({"trades", "quotes", "bars"}),
    latest_snapshot=False,
    trades=True,
    quotes=True,
    corporate_actions=False,
    reference_series=False,
    max_live_symbols=30,  # Basic plan: "Websocket subscriptions 30 symbols"
    historical_lookback="since 2016",
    quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
)

# U.S. symbols: letters, digits and the punctuation Nasdaq/NYSE use for classes (BRK.B), no path
_SYMBOL = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-")

SessionClassifier = Callable[[int], SessionKind]


def _error(category: ProviderErrorCategory, message: str, **extra: Any) -> ProviderError:
    return ProviderError(PROVIDER_ID, category, message, **extra)


def _iso(ns: int) -> str:
    return datetime.fromtimestamp(ns / NS_PER_SECOND, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _decimal(value: object, name: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise InvalidMarketDataError(f"{name} is not a number: {value!r}") from exc
    if not number.is_finite():
        raise InvalidMarketDataError(f"{name} is not finite")
    return number


def _parse_time_ns(value: object) -> int:
    """RFC 3339, to the nanosecond. Alpaca sends seconds with an optional fraction and `Z`."""

    if not isinstance(value, str) or not value.endswith("Z"):
        raise InvalidMarketDataError(f"bar time is not an RFC 3339 UTC string: {value!r}")
    text = value[:-1]
    fraction = ""
    if "." in text:
        text, _, fraction = text.partition(".")
        if not fraction.isdigit() or len(fraction) > 9:
            raise InvalidMarketDataError(f"bar time has a bad fraction: {value!r}")
    try:
        whole = datetime.strptime(text, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
    except ValueError as exc:
        raise InvalidMarketDataError(f"bar time is not a date: {value!r}") from exc
    return int(whole.timestamp()) * NS_PER_SECOND + int(fraction.ljust(9, "0") or 0)


def raise_for_status(response: httpx.Response) -> None:
    """Map a non-success answer from either Alpaca host to a ProviderError (shared by the bars
    adapter and the calendar client): 429 carries the wait the headers state, 401/403 are never
    retried, 5xx are transient. Nothing from the response body is copied into the error."""

    status = response.status_code
    if status < 400:
        return
    retry_after: float | None = None
    try:
        retry_after = float(response.headers.get("retry-after", ""))
    except ValueError:
        reset = response.headers.get("x-ratelimit-reset", "")
        if reset.isdigit():  # the UNIX epoch at which the quota changes
            retry_after = max(0.0, float(reset) - time.time())
    detail = f"HTTP {status}"
    if status == 429:
        raise _error(
            ProviderErrorCategory.RATE_LIMIT,
            detail,
            http_status=status,
            retry_after_seconds=retry_after,
        )
    if status == 401:
        raise _error(
            ProviderErrorCategory.AUTH,
            "the keys were refused or are missing",
            http_status=status,
        )
    if status == 403:
        raise _error(
            ProviderErrorCategory.ENTITLEMENT, "forbidden for this plan", http_status=status
        )
    if status == 404:
        raise _error(ProviderErrorCategory.NOT_FOUND, detail, http_status=status)
    if 400 <= status < 500:
        raise _error(ProviderErrorCategory.INVALID_REQUEST, detail, http_status=status)
    raise _error(
        ProviderErrorCategory.TRANSIENT,
        detail,
        http_status=status,
        retry_after_seconds=retry_after,
    )


class AlpacaMarketDataProvider:
    provider_id = PROVIDER_ID
    capabilities = CAPABILITIES

    def __init__(
        self,
        api_key_id: str,
        api_secret_key: str,
        *,
        client: httpx.AsyncClient | None = None,
        clock_ns: Callable[[], int] = time.time_ns,
        settle_after_seconds: int = 90,
        session_classifier: SessionClassifier | None = None,
        metrics: DataMetrics | None = None,
    ) -> None:
        if not api_key_id.strip() or not api_secret_key.strip():
            raise ValueError("Alpaca needs both a key id and a secret key")
        self._metrics = metrics if metrics is not None else DEFAULT_METRICS
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=BASE_URL, timeout=DEFAULT_TIMEOUT_SECONDS
        )
        # the secret travels in a header only; this dict is never logged or put in an error
        self._headers = {
            "APCA-API-KEY-ID": api_key_id,
            "APCA-API-SECRET-KEY": api_secret_key,
            "Accept": "application/json",
            "User-Agent": "trading-platform-research/0.1",
        }
        self._clock_ns = clock_ns
        self._settle_after = settle_after_seconds
        self._classify = session_classifier

    def __repr__(self) -> str:  # never show the headers
        return f"AlpacaMarketDataProvider(feed={FEED_ID!r})"

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    # -- bars -----------------------------------------------------------------------------------
    async def fetch_bars(self, request: BarFetchRequest) -> BarFetchResult:
        assert_bar_request_supported(PROVIDER_ID, CAPABILITIES, request)
        adjustment = ADJUSTMENTS.get(request.adjustment_mode)
        if adjustment is None:
            raise _error(
                ProviderErrorCategory.INVALID_REQUEST,
                f"adjustment mode {request.adjustment_mode.value} is not an Alpaca option",
            )
        symbol = request.provider_symbol.upper()
        if not symbol or not set(symbol) <= _SYMBOL:
            raise _error(ProviderErrorCategory.INVALID_REQUEST, "not a U.S. equity symbol")

        # `end` is documented as INCLUSIVE: stop one second short so the next window's first bar is
        # not fetched twice (a bar starts on a whole second)
        params: dict[str, str] = {
            "symbols": symbol,
            "timeframe": TIMEFRAMES[request.timeframe_seconds],
            "start": _iso(request.start_ns),
            "end": _iso(request.end_ns - NS_PER_SECOND),
            "feed": FEED_ID,  # the documented default is `sip`, which the Basic plan cannot read
            "adjustment": adjustment,
            "limit": str(MAX_PAGE_SIZE),
            "sort": "asc",
        }
        bars: dict[int, MarketBar] = {}
        raw: list[RawResponse] = []
        rejected = 0
        requests_made = 0
        page_token: str | None = None
        for _ in range(MAX_PAGES_PER_REQUEST):
            page_params = dict(params)
            if page_token:
                page_params["page_token"] = page_token
            payload, answer = await self._get("/v2/stocks/bars", page_params)
            raw.append(answer)
            requests_made += 1
            rows = payload["bars"].get(symbol, [])
            if not isinstance(rows, list):
                raise _error(ProviderErrorCategory.SCHEMA, "bars for the symbol are not a list")
            for row in rows:
                try:
                    bar = self._bar(request, row)
                except InvalidMarketDataError:
                    rejected += 1  # quarantined, never repaired (M4.39)
                    continue
                if request.start_ns <= bar.bar_start_ns < request.end_ns:
                    bars[bar.bar_start_ns] = bar
            token = payload.get("next_page_token")
            if not token:
                break
            if not isinstance(token, str):
                raise _error(ProviderErrorCategory.SCHEMA, "next_page_token is not a string")
            page_token = token
        else:
            raise _error(ProviderErrorCategory.SCHEMA, "the provider kept paging: stopped")

        warnings: list[str] = []
        if rejected:
            warnings.append(
                f"{rejected} bar(s) broke OHLC invariants and were rejected, not repaired"
            )
        if request.timeframe_seconds == 86400:
            warnings.append(DAILY_WARNING)
        unknown = sum(1 for bar in bars.values() if bar.session_kind is SessionKind.UNKNOWN)
        if unknown:
            warnings.append(
                f"{unknown} bar(s) have an UNKNOWN session: no stored exchange calendar covers "
                "them (`market-data calendar-refresh`), so a regular-hours query will leave them "
                "out until it does"
            )
        if request.end_ns > self._clock_ns() - RESTRICTED_WINDOW_NS:
            warnings.append(
                "the Basic plan withholds the latest 15 minutes of history; the newest bars of "
                "this range may be missing until that window passes"
            )
        return BarFetchResult(
            bars=[bars[key] for key in sorted(bars)],
            request_count=requests_made,
            warnings=tuple(warnings),
            raw=tuple(raw),
        )

    async def _get(self, path: str, params: dict[str, str]) -> tuple[dict[str, Any], RawResponse]:
        started = time.monotonic()
        try:
            response = await self._client.get(path, params=params, headers=self._headers)
        except httpx.TimeoutException as exc:
            self._record(started, "transport_error", "timeout")
            raise _error(ProviderErrorCategory.TRANSIENT, "request timed out") from exc
        except httpx.HTTPError as exc:
            self._record(started, "transport_error", "network")
            raise _error(
                ProviderErrorCategory.TRANSIENT, f"network error: {type(exc).__name__}"
            ) from exc
        self._record(started, response.status_code)
        raise_for_status(response)
        try:
            payload = response.json(parse_float=Decimal)
        except ValueError as exc:
            raise _error(ProviderErrorCategory.PARSE, "the response is not JSON") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("bars"), dict):
            raise _error(ProviderErrorCategory.SCHEMA, "unexpected bars response shape")
        return payload, RawResponse(
            request={"method": "GET", "host": BASE_URL, "path": path, **params},
            status=response.status_code,
            body=response.content,
        )

    def _record(self, started: float, status: int | str, error_type: str | None = None) -> None:
        self._metrics.request(PROVIDER_ID, status, (time.monotonic() - started) * 1000.0)
        if isinstance(status, int) and status < 400:
            self._metrics.success(PROVIDER_ID)
        else:
            self._metrics.error(
                PROVIDER_ID,
                error_type or error_type_for_status(status if isinstance(status, int) else 0),
            )

    def _bar(self, request: BarFetchRequest, row: Any) -> MarketBar:
        if not isinstance(row, dict):
            raise InvalidMarketDataError("a bar is not an object")
        start_ns = _parse_time_ns(row.get("t"))
        timeframe = request.timeframe_seconds
        end_ns = start_ns + timeframe * NS_PER_SECOND
        now = self._clock_ns()
        if timeframe == 86400:
            session = SessionKind.REGULAR
        elif self._classify is not None:
            session = self._classify(start_ns)
        else:
            session = SessionKind.UNKNOWN
        vwap = row.get("vw")
        count = row.get("n")
        return MarketBar(
            instrument_id=request.instrument_id
            if isinstance(request.instrument_id, uuid.UUID)
            else uuid.UUID(str(request.instrument_id)),
            provider_id=PROVIDER_ID,
            feed_id=FEED_ID,
            quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
            timeframe_seconds=timeframe,
            bar_start_ns=start_ns,
            bar_end_ns=end_ns,
            open=_decimal(row.get("o"), "open"),
            high=_decimal(row.get("h"), "high"),
            low=_decimal(row.get("l"), "low"),
            close=_decimal(row.get("c"), "close"),
            volume=_decimal(row.get("v"), "volume"),
            vwap=_decimal(vwap, "vwap") if vwap is not None else None,
            trade_count=int(count)
            if isinstance(count, int) and not isinstance(count, bool)
            else None,
            adjustment_mode=request.adjustment_mode,
            aggregation_origin=AggregationOrigin.PROVIDER_NATIVE,
            session_kind=session,
            revision=1,
            settlement_state=settlement_state(end_ns, now, settle_after_seconds=self._settle_after),
            received_at_ns=now,
            last_observed_at_ns=now,
        )

    # -- not implemented, said plainly -----------------------------------------------------------
    async def fetch_latest(self, request: LatestRequest) -> LatestResult:
        raise _error(ProviderErrorCategory.INVALID_REQUEST, "latest snapshots are not implemented")

    async def stream(self, subscriptions: SubscriptionSet) -> AsyncIterator[ProviderEvent]:
        raise _error(
            ProviderErrorCategory.INVALID_REQUEST,
            "streaming runs through AlpacaWsTransport and LiveManager, not through this adapter",
        )
        yield ProviderEvent()  # pragma: no cover - makes this an async generator

    async def health(self) -> ProviderHealth:
        """One cheap authenticated request: the newest minute bar of one symbol (documented endpoint
        `GET /v2/stocks/bars/latest`); a 401/403 says the keys or the plan are wrong."""

        checked = self._clock_ns()
        try:
            response = await self._client.get(
                "/v2/stocks/bars/latest",
                params={"symbols": "AAPL", "feed": FEED_ID},
                headers=self._headers,
            )
        except httpx.HTTPError as exc:
            return ProviderHealth(False, f"unreachable: {type(exc).__name__}", checked)
        return ProviderHealth(response.status_code == 200, f"HTTP {response.status_code}", checked)
