"""BLS Public Data API v2 REST client (M0.11.1 endpoint, M0.11.3 example request).

Unlike the other M00 adapters, BLS's timeseries endpoint is a POST with a
JSON body, not a GET with query parameters.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime

import httpx

from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import NO_RETRY, ProviderHttp
from trading_platform.data_sources.providers.bls.models import BlsResponse
from trading_platform.data_sources.providers.bls.rate_limit import (
    BLS_DAILY_REQUEST_BUDGET,
    BLS_UNREGISTERED_DAILY_REQUEST_BUDGET,
    TokenBucketRateLimiter,
    build_bls_rate_limiter,
)
from trading_platform.data_sources.rate_limit import DailyRequestBudget

BASE_URL = "https://api.bls.gov/publicAPI/v2/timeseries/data/"

#: Unregistered access allows at most 25 series per request/25 daily queries;
#: registered v2 access allows up to 50 series per request (M0.11.2).
MAX_SERIES_PER_REQUEST_UNREGISTERED = 25
MAX_SERIES_PER_REQUEST_REGISTERED = 50


class BlsRestClient:
    def __init__(
        self,
        *,
        registration_key: str | None = None,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        rate_limiter: TokenBucketRateLimiter | None = None,
        sleep: Callable[[float], None] = time.sleep,
        daily_budget: DailyRequestBudget | None = None,
        http: ProviderHttp | None = None,
    ) -> None:
        self._registration_key = registration_key
        self._base_url = base_url
        self._rate_limiter = rate_limiter or build_bls_rate_limiter()
        self._sleep = sleep
        # M0.11.2 / M0.40: the daily query budget, kept under the published limit; every attempt,
        # a retry included, spends from it, and an empty budget raises QuotaExhausted (M0.46).
        self._budget = daily_budget or DailyRequestBudget(
            BLS_DAILY_REQUEST_BUDGET if registration_key else BLS_UNREGISTERED_DAILY_REQUEST_BUDGET,
            provider="bls",
        )
        self._client = (
            http
            if http is not None
            else ProviderHttp(
                provider="bls",
                transport=transport,
                rate_limiter=self._rate_limiter,
                budget=self._budget,
                sleep=sleep,
            )
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> BlsRestClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self, *, series_id: str = "CUUR0000SA0", year: int | None = None) -> ProviderHealth:
        """M0.37: one series, one year, one request, no retry.

        It spends one query of the daily budget (20 unregistered, 450 registered), so it is meant to
        run before a batch, not on a timer (M0.37: 30-60 minutes or before a batch).
        """
        probe_year = year if year is not None else datetime.now(UTC).year
        body: dict[str, object] = {
            "seriesid": [series_id],
            "startyear": str(probe_year),
            "endyear": str(probe_year),
        }
        if self._registration_key:
            body["registrationkey"] = self._registration_key

        def ping() -> None:
            self._client.post(
                self._base_url, json=body, safe_read=True, retry=NO_RETRY
            ).raise_for_status()

        return self._client.health(ping)

    def get_timeseries(
        self, series_ids: list[str], *, start_year: int, end_year: int
    ) -> BlsResponse:
        max_allowed = (
            MAX_SERIES_PER_REQUEST_REGISTERED
            if self._registration_key
            else MAX_SERIES_PER_REQUEST_UNREGISTERED
        )
        if len(series_ids) > max_allowed:
            raise ValueError(
                f"{len(series_ids)} series requested, exceeds the "
                f"{'registered' if self._registration_key else 'unregistered'} "
                f"limit of {max_allowed} per request (M0.11.2)"
            )

        body = {
            "seriesid": series_ids,
            "startyear": str(start_year),
            "endyear": str(end_year),
        }
        if self._registration_key:
            body["registrationkey"] = self._registration_key

        # a timeseries query is a POST that only reads, so the shared layer may retry it
        response = self._client.post(self._base_url, json=body, safe_read=True)
        response.raise_for_status()
        return BlsResponse.model_validate(response.json())
