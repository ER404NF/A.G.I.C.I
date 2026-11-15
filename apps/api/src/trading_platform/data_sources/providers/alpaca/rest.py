"""Alpaca Market Data REST client (M0.7.3, M0.7.5-M0.7.8).

Pagination (M0.7.5): always follow ``next_page_token`` until null.
Caching (M0.38): a historical range is cached once it is old enough to be
final (past Alpaca's free-tier 15-minute restricted window on the latest
data), keyed by provider + request + adjustment so a mutated request never
returns a stale cached answer.
Rate limiting (M0.40): every request goes through the injected limiter
before being sent.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx

from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import ProviderHttp
from trading_platform.data_sources.providers.alpaca.auth import build_auth_headers
from trading_platform.data_sources.providers.alpaca.models import (
    AlpacaLatestQuoteResponse,
    AlpacaRawBar,
    AlpacaRawQuote,
    parse_bars_page,
)
from trading_platform.data_sources.rate_limit import TokenBucketRateLimiter

BASE_URL = "https://data.alpaca.markets"

#: Free Basic plan restricts the most recent 15 minutes of historical data
#: (spec/milestones/M00.md M0.7.1); a range ending before that window is final
#: and safe to cache indefinitely (M0.38).
RESTRICTED_WINDOW = timedelta(minutes=15)


def is_range_final(end: datetime, *, now: datetime) -> bool:
    return end <= now - RESTRICTED_WINDOW


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class AlpacaRestClient:
    def __init__(
        self,
        api_key_id: str,
        api_secret_key: str,
        *,
        feed: str = "iex",
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        rate_limiter: TokenBucketRateLimiter | None = None,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        http: ProviderHttp | None = None,
    ) -> None:
        self._feed = feed
        self._headers = build_auth_headers(api_key_id, api_secret_key)
        # M0.39/M0.40/M0.47: retry, the rate limiter (every attempt passes it) and metrics live in
        # the shared layer; a 429 is waited out per Retry-After or the backoff schedule.
        self._client = (
            http
            if http is not None
            else ProviderHttp(
                provider="alpaca_iex",
                base_url=base_url,
                transport=transport,
                rate_limiter=rate_limiter,
                sleep=sleep,
            )
        )
        self._rate_limiter = rate_limiter
        self._sleep = sleep
        self._now = now
        self._historical_cache: dict[tuple, dict[str, list[AlpacaRawBar]]] = {}

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> AlpacaRestClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _get(self, path: str, params: dict) -> dict:
        response = self._client.get(path, params=params, headers=self._headers)
        response.raise_for_status()
        return response.json()

    def get_bars_multi(
        self,
        symbols: list[str],
        timeframe: str,
        start: datetime,
        end: datetime,
        *,
        adjustment: str = "raw",
    ) -> dict[str, list[AlpacaRawBar]]:
        """M0.7.5 historical multi-symbol bars, paginated to completion."""
        cache_key = (tuple(sorted(symbols)), timeframe, start, end, adjustment, self._feed)
        cached = self._historical_cache.get(cache_key)
        if cached is not None:
            return cached

        all_bars: dict[str, list[AlpacaRawBar]] = {}
        page_token: str | None = None
        while True:
            params = {
                "symbols": ",".join(symbols),
                "timeframe": timeframe,
                "start": _iso(start),
                "end": _iso(end),
                "feed": self._feed,
                "adjustment": adjustment,
            }
            if page_token:
                params["page_token"] = page_token
            page = parse_bars_page(self._get("/v2/stocks/bars", params))
            for symbol, bars in page.bars.items():
                all_bars.setdefault(symbol, []).extend(bars)
            page_token = page.next_page_token
            if not page_token:
                break

        if is_range_final(end, now=self._now()):
            self._historical_cache[cache_key] = all_bars
        return all_bars

    def get_bars_single(
        self,
        symbol: str,
        timeframe: str,
        start: datetime,
        end: datetime,
        *,
        adjustment: str = "raw",
    ) -> list[AlpacaRawBar]:
        """M0.7.6 historical single-symbol bars, paginated to completion."""
        cache_key = ((symbol,), timeframe, start, end, adjustment, self._feed)
        cached = self._historical_cache.get(cache_key)
        if cached is not None:
            return cached[symbol]

        bars: list[AlpacaRawBar] = []
        page_token: str | None = None
        while True:
            params = {
                "timeframe": timeframe,
                "start": _iso(start),
                "end": _iso(end),
                "feed": self._feed,
                "adjustment": adjustment,
            }
            if page_token:
                params["page_token"] = page_token
            page = parse_bars_page(self._get(f"/v2/stocks/{symbol}/bars", params))
            bars.extend(page.bars.get(symbol, []))
            page_token = page.next_page_token
            if not page_token:
                break

        if is_range_final(end, now=self._now()):
            self._historical_cache[cache_key] = {symbol: bars}
        return bars

    def get_latest_quote(self, symbol: str) -> AlpacaRawQuote:
        """M0.7.7 latest quote."""
        payload = self._get(f"/v2/stocks/{symbol}/quotes/latest", {"feed": self._feed})
        return AlpacaLatestQuoteResponse.model_validate(payload).quote

    def health(self, *, probe_symbol: str = "AAPL") -> ProviderHealth:
        """M0.37: the latest minute bar of one symbol, one request, no retry."""
        return self._client.probe(
            f"/v2/stocks/{probe_symbol}/bars/latest",
            params={"feed": self._feed},
            headers=self._headers,
        )

    def get_latest_bar(self, symbol: str) -> AlpacaRawBar:
        """M0.7.8 latest minute bar."""
        payload = self._get(f"/v2/stocks/{symbol}/bars/latest", {"feed": self._feed})
        return AlpacaRawBar.model_validate(payload["bar"])
