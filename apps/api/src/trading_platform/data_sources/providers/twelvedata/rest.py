"""
Twelve Data REST client (M0.17; docs read 2026-11-03).

Base ``https://api.twelvedata.com``. The key goes in the ``Authorization: apikey <key>`` header, the
method the docs recommend, so it is never in a URL. Every request is paid for in credits (one per
symbol for a time series, one for ``/api_usage``) out of the plan's budget, so:

* a request is spent from ``TwelveDataCreditBudget`` BEFORE it is sent, and a non-critical request
  is refused (``TwelveDataQuotaDegraded``) once the daily reserve is reached (M0.17:
  ``DEGRADED_QUOTA``, "do not spend for noncritical queries");
* a request is never retried (a retry would spend the credits again): the shared layer is given
  ``NO_RETRY``;
* ``/api_usage`` reports the server's own count so the local budget can be checked against it.

The Basic plan's numbers (8 credits a minute, 800 a day) are the project's; the account's real plan
limit is whatever ``/api_usage`` returns, which needs the owner's key (OWNER-ACTIONS #2e).
"""

from __future__ import annotations

from typing import Any

import httpx

from trading_platform.data_sources.errors import SafeProviderError
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import NO_RETRY, ProviderHttp
from trading_platform.data_sources.providers.twelvedata.credit_budget import TwelveDataCreditBudget
from trading_platform.data_sources.providers.twelvedata.models import (
    TdApiUsage,
    TdTimeSeries,
    parse_api_usage,
    parse_time_series,
)
from trading_platform.data_sources.retry import parse_retry_after

BASE_URL = "https://api.twelvedata.com"
MAX_OUTPUTSIZE = 5000  # the documented range is 1..5000
#: The intervals the docs list (the mapper supports the intraday ones).
INTERVALS = frozenset(
    {"1min", "5min", "15min", "30min", "45min", "1h", "2h", "4h", "8h", "1day", "1week", "1month"}
)


class TwelveDataQuotaDegraded(SafeProviderError):
    """The credit budget refused a non-critical (or unaffordable) request; nothing was sent."""

    def __init__(self, status: str, remaining_daily: int) -> None:
        self.status = status
        self.remaining_daily = remaining_daily
        super().__init__(
            f"twelve_data: request not sent ({status}; {remaining_daily} daily credits left)"
        )


class TwelveDataApiError(SafeProviderError):
    """Twelve Data answered ``{code, message, status: "error"}`` (or an HTTP error)."""

    def __init__(self, code: int | str, message: str, retry_after_seconds: float | None = None):
        self.code = code
        self.message = message
        self.retry_after_seconds = retry_after_seconds
        super().__init__(f"twelve_data error {code}: {message}")


class TwelveDataRestClient:
    def __init__(
        self,
        api_key: str,
        *,
        budget: TwelveDataCreditBudget | None = None,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        http: ProviderHttp | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("api_key must not be empty (M0.17: a free key)")
        self._headers = {"Authorization": f"apikey {api_key}"}
        self._base_url = base_url.rstrip("/")
        self.budget = budget if budget is not None else TwelveDataCreditBudget()
        self._client = (
            http
            if http is not None
            else ProviderHttp(provider="twelve_data", transport=transport, retry=NO_RETRY)
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> TwelveDataRestClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- one paid call ---------------------------------------------------------------------------
    def _get(
        self, path: str, params: dict[str, str], *, cost: int, critical: bool
    ) -> dict[str, Any]:
        if not self.budget.try_spend(cost, critical=critical):
            raise TwelveDataQuotaDegraded(self.budget.status, self.budget.remaining_daily_credits)
        response = self._client.get(
            f"{self._base_url}/{path}", params=params, headers=self._headers, retry=NO_RETRY
        )
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict) and body.get("status") == "error":
            code = body.get("code", response.status_code)
            retry = parse_retry_after(response.headers) if code == 429 else None
            raise TwelveDataApiError(code, str(body.get("message", ""))[:300], retry)
        if response.status_code >= 400:
            retry = parse_retry_after(response.headers) if response.status_code == 429 else None
            raise TwelveDataApiError(response.status_code, f"HTTP {response.status_code}", retry)
        if not isinstance(body, dict):
            raise TwelveDataApiError("PARSE", "the response is not a JSON object")
        return body

    # -- endpoints -------------------------------------------------------------------------------
    def get_time_series(
        self,
        symbol: str,
        interval: str,
        *,
        outputsize: int = 30,
        start_date: str | None = None,
        end_date: str | None = None,
        critical: bool = False,
    ) -> TdTimeSeries:
        """Raw (unadjusted) bars in UTC for one symbol; one credit."""

        if not symbol or any(c in symbol for c in "&?= \n"):
            raise ValueError("symbol must be a plain ticker such as AAPL or EUR/USD")
        if interval not in INTERVALS:
            raise ValueError(f"interval must be one of {sorted(INTERVALS)}")
        if not 1 <= outputsize <= MAX_OUTPUTSIZE:
            raise ValueError(f"outputsize must be 1..{MAX_OUTPUTSIZE}")
        params = {
            "symbol": symbol,
            "interval": interval,
            "outputsize": str(outputsize),
            "adjust": "none",  # raw prices, so the bar is labelled RAW honestly
            "timezone": "UTC",  # ignored by the API for daily and longer intervals
            "order": "asc",
            "format": "JSON",
        }
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        return parse_time_series(self._get("time_series", params, cost=1, critical=critical))

    def get_api_usage(self, *, critical: bool = True) -> TdApiUsage:
        """The server's own count of requests today and this minute; one credit."""

        return parse_api_usage(
            self._get("api_usage", {"format": "JSON"}, cost=1, critical=critical)
        )

    # -- health (M0.37) --------------------------------------------------------------------------
    def health(self) -> ProviderHealth:
        """``/api_usage`` costs a credit, so health is on demand only (M0.37: "on-demand to conserve
        quota"); a refused spend is reported as DOWN with the budget's status, nothing is sent."""

        def ping() -> None:
            self.get_api_usage(critical=False)

        return self._client.health(ping)
