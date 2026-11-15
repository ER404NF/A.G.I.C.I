"""FRED REST client (M0.10.2 authentication, M0.10.3 base endpoint,
M0.10.4 series observations, M0.10.5 point-in-time modes).

M0.10.5 requires two explicit, mutually exclusive query modes so a caller
can never silently combine `backtest_2018 + today's revised historical
macro series`: `REVISED_RESEARCH` (today's revised view, the default FRED
behavior) and `POINT_IN_TIME` (a mandatory `as_of` date, required for
promotion-grade backtests). There is no default mode — the caller must
choose.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum

import httpx

from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import ProviderHttp
from trading_platform.data_sources.providers.fred.models import FredRawObservation
from trading_platform.data_sources.rate_limit import TokenBucketRateLimiter

BASE_URL = "https://api.stlouisfed.org/fred"

#: FRED documents up to 120 requests a minute before a 429 (the errors page); 100 leaves headroom.
FRED_SAFE_REQUESTS_PER_MINUTE = 100
#: A series whose latest observation is a one-row health probe (documented parameters only).
HEALTH_PROBE_SERIES = "DGS10"


class FredQueryMode(StrEnum):
    REVISED_RESEARCH = "REVISED_RESEARCH"
    POINT_IN_TIME = "POINT_IN_TIME"


class FredRestClient:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        http: ProviderHttp | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("api_key must not be empty (M0.10.2)")
        self._api_key = api_key
        self._client = (
            http
            if http is not None
            else ProviderHttp(
                provider="fred",
                base_url=base_url,
                transport=transport,
                rate_limiter=TokenBucketRateLimiter(FRED_SAFE_REQUESTS_PER_MINUTE),
            )
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> FredRestClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        """M0.37: the newest observation of one series, one request, no retry."""
        params = {
            "series_id": HEALTH_PROBE_SERIES,
            "api_key": self._api_key,
            "file_type": "json",
            "limit": 1,
            "sort_order": "desc",
        }
        return self._client.probe("/series/observations", params=params)

    def get_series_observations(
        self,
        series_id: str,
        *,
        mode: FredQueryMode,
        as_of: date | None = None,
    ) -> list[FredRawObservation]:
        params = {"series_id": series_id, "api_key": self._api_key, "file_type": "json"}
        if mode is FredQueryMode.POINT_IN_TIME:
            if as_of is None:
                raise ValueError("POINT_IN_TIME mode requires an explicit as_of date (M0.10.5)")
            params["realtime_start"] = as_of.isoformat()
            params["realtime_end"] = as_of.isoformat()
        elif as_of is not None:
            raise ValueError("REVISED_RESEARCH mode does not take an as_of date")

        response = self._client.get("/series/observations", params=params)
        response.raise_for_status()
        payload = response.json()
        return [FredRawObservation.model_validate(o) for o in payload["observations"]]
