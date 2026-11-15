"""EIA open-data API v2 client (M0.13; documentation read 2026-11-03).

The key is a query parameter, so nothing here puts a URL or an httpx message into an exception, a
metric or a health result.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from trading_platform.data_sources.errors import SafeProviderError
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import NO_RETRY, ProviderHttp, RetryPolicy
from trading_platform.data_sources.providers.eia.models import (
    EiaDataResponse,
    EiaRouteMetadata,
    parse_data,
    parse_metadata,
)
from trading_platform.data_sources.rate_limit import TokenBucketRateLimiter
from trading_platform.data_sources.retry import RETRYABLE_STATUS_CODES, parse_retry_after

BASE_URL = "https://api.eia.gov/v2"

#: At most this many rows come back in one request (the documentation's 5,000-row limit).
MAX_ROWS_PER_REQUEST = 5000
#: Pages fetched for one logical request before giving up: a runaway ``total`` must not loop.
MAX_PAGES = 200

#: EIA publishes no limit, only that a burst below 5 a second and about 9,000 an hour is not
#: throttled (FAQ). Two a second stays far under both.
EIA_SAFE_REQUESTS_PER_MINUTE = 120
EIA_RETRY_POLICY = RetryPolicy(retry_statuses=RETRYABLE_STATUS_CODES - {429})

_ROUTE = re.compile(r"^[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*$")
_FACET = re.compile(r"^[A-Za-z0-9_-]+$")
_FREQUENCY = re.compile(r"^[A-Za-z0-9_-]+$")


class EiaApiError(SafeProviderError):
    """EIA answered with an error (bad parameter, unknown route, bad key, throttled key)."""

    def __init__(self, code: int | str, message: str, retry_after_seconds: float | None = None):
        self.code = code
        self.message = message
        self.retry_after_seconds = retry_after_seconds
        super().__init__(f"EIA error {code}: {message}")


class EiaRestClient:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        http: ProviderHttp | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("api_key must not be empty (M0.13: a free registered key)")
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._client = (
            http
            if http is not None
            else ProviderHttp(
                provider="eia",
                transport=transport,
                rate_limiter=TokenBucketRateLimiter(EIA_SAFE_REQUESTS_PER_MINUTE, capacity=4),
                retry=EIA_RETRY_POLICY,
            )
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> EiaRestClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- one call --------------------------------------------------------------------------------
    def _get(
        self, path: str, params: Mapping[str, Any], *, retry: RetryPolicy | None = None
    ) -> dict[str, Any]:
        query = {"api_key": self._api_key, **params}
        response = self._client.get(f"{self._base_url}/{path}", params=query, retry=retry)
        if response.status_code >= 400:
            raise self._error(response)
        try:
            body = response.json()
        except ValueError as exc:
            raise EiaApiError("PARSE", "the response is not JSON") from exc
        if isinstance(body, dict) and "error" in body:
            raise EiaApiError(body.get("code", "ERROR"), str(body["error"])[:300])
        if not isinstance(body, dict):
            raise EiaApiError("PARSE", "the response is not a JSON object")
        return body

    @staticmethod
    def _error(response: httpx.Response) -> EiaApiError:
        message = f"HTTP {response.status_code}"
        try:
            body = response.json()
            if isinstance(body, dict) and "error" in body:
                message = str(body["error"])[:300]
        except ValueError:
            pass
        retry_after = parse_retry_after(response.headers) if response.status_code == 429 else None
        return EiaApiError(response.status_code, message, retry_after)

    # -- metadata --------------------------------------------------------------------------------
    def get_route(self, route: str = "") -> EiaRouteMetadata:
        """A node of EIA's tree: child routes, or a dataset's frequencies, facets and columns."""

        self._check_route(route, allow_empty=True)
        return parse_metadata(self._get(route, {}))

    # -- data ------------------------------------------------------------------------------------
    def get_data_page(
        self,
        route: str,
        *,
        frequency: str,
        columns: Sequence[str],
        facets: Mapping[str, Sequence[str]] | None = None,
        start: str | None = None,
        end: str | None = None,
        descending: bool = True,
        offset: int = 0,
        length: int = MAX_ROWS_PER_REQUEST,
    ) -> EiaDataResponse:
        self._check_route(route)
        if not _FREQUENCY.match(frequency):
            raise ValueError("frequency must be a plain identifier such as monthly")
        if not columns or not all(_FACET.match(c) for c in columns):
            raise ValueError("columns must name at least one data column")
        if not 0 < length <= MAX_ROWS_PER_REQUEST or offset < 0:
            raise ValueError(f"length must be 1..{MAX_ROWS_PER_REQUEST} and offset >= 0")
        params: dict[str, Any] = {
            "frequency": frequency,
            "data[]": list(columns),
            "sort[0][column]": "period",
            "sort[0][direction]": "desc" if descending else "asc",
            "offset": str(offset),
            "length": str(length),
        }
        for facet, values in (facets or {}).items():
            if not _FACET.match(facet) or not values:
                raise ValueError("a facet needs a plain identifier and at least one value")
            params[f"facets[{facet}][]"] = list(values)
        if start:
            params["start"] = start
        if end:
            params["end"] = end
        return parse_data(self._get(f"{route}/data", params))

    def get_data(self, route: str, **kwargs: Any) -> tuple[EiaDataResponse, list[dict[str, Any]]]:
        """Every row the query matches, fetched page by page (EIA caps a page at 5,000 rows).

        Returns the first page's envelope (frequency, date format) and all rows. A ``total`` that
        promises more rows than ``MAX_PAGES`` pages can hold raises instead of looping.
        """

        first = self.get_data_page(route, offset=0, **kwargs)
        rows = list(first.data)
        total = first.total_rows
        pages = 1
        while len(rows) < total:
            if pages >= MAX_PAGES or not first.data:
                raise EiaApiError("PAGING", f"{total} rows promised, {len(rows)} fetched")
            page = self.get_data_page(route, offset=len(rows), **kwargs)
            if not page.data:
                raise EiaApiError("PAGING", f"{total} rows promised, {len(rows)} fetched")
            rows.extend(page.data)
            pages += 1
        return first, rows

    @staticmethod
    def _check_route(route: str, *, allow_empty: bool = False) -> None:
        if route == "" and allow_empty:
            return
        if not _ROUTE.match(route):
            raise ValueError("route must look like electricity/retail-sales")

    # -- health (M0.37) --------------------------------------------------------------------------
    def health(self) -> ProviderHealth:
        """The root of the tree: metadata only, no rows, one request, no retry."""

        def ping() -> None:
            self._get("", {}, retry=NO_RETRY)

        return self._client.health(ping)


__all__ = ["BASE_URL", "EiaApiError", "EiaRestClient"]
