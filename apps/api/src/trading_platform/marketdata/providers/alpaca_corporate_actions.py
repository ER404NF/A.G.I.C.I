"""Alpaca's corporate-actions endpoint (CLOSEOUT 04-06; M4.7, M4.41; ADR-0085).

Built from Alpaca's own documentation, read on 2026-11-06 (docs.alpaca.markets, "Corporate
actions"): ``GET https://data.alpaca.markets/v1/corporate-actions`` with ``symbols`` and
``cusips`` (comma-separated), ``types`` (comma-separated; all if omitted), ``start`` / ``end``
(``YYYY-MM-DD``, both INCLUSIVE, default the current day, matched against ``process_date``),
``ids`` (exclusive with every other filter), ``limit`` (1-1000, default 100, "the total number of
data points"), ``page_token``, ``sort``, ``region`` (``us`` default) and ``data_quality``
(``complete`` default: actions still missing a required field are left out). The answer is paged
by ``next_page_token``. Authentication is the same ``APCA-API-KEY-ID`` / ``APCA-API-SECRET-KEY``
header pair as the bars; the status codes are 400, 401, 403, 429 and 500.

What the page does not say, and this client therefore does not assume: the plan that may read it
(Basic included or not), the numeric rate limit, a date-range limit, the earliest date. A 403 is
reported as it is. The keys travel only in the documented header pair to this one fixed host. This
client has never called the real service (it needs the owner's keys, OWNER-ACTIONS 2).
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import date

import httpx

from trading_platform.data_sources.metrics import (
    DEFAULT_METRICS,
    DataMetrics,
    error_type_for_status,
)
from trading_platform.marketdata.providers.alpaca_rest import raise_for_status
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

PROVIDER_ID = "alpaca_corporate_actions"  # its own metrics label
BASE_URL = "https://data.alpaca.markets"
PATH = "/v1/corporate-actions"
DEFAULT_TIMEOUT_SECONDS = 20.0
MAX_PAGE_SIZE = 1000  # the documented `limit` ceiling
_SYMBOL = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-")


class AlpacaCorporateActionsClient:
    def __init__(
        self,
        api_key_id: str,
        api_secret_key: str,
        *,
        client: httpx.AsyncClient | None = None,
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

    def __repr__(self) -> str:  # never show the headers
        return "AlpacaCorporateActionsClient()"

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def fetch_page(
        self,
        symbols: Sequence[str],
        start: date,
        end: date,
        *,
        types: Sequence[str] = (),
        page_token: str | None = None,
    ) -> bytes:
        """One page of the raw answer for ``symbols`` whose ``process_date`` lies in
        ``start..end`` inclusive. Symbols are checked before anything is sent."""

        if not symbols:
            raise _refused("no symbol was given")
        cleaned = [s.strip().upper() for s in symbols]
        if any(not s or not set(s) <= _SYMBOL for s in cleaned):
            raise _refused("a symbol is not a U.S. equity symbol")
        if start > end:
            raise _refused("the range is reversed (start is after end)")
        params = {
            "symbols": ",".join(cleaned),
            "start": start.isoformat(),
            "end": end.isoformat(),
            "limit": str(MAX_PAGE_SIZE),
            "sort": "asc",
            "region": "us",  # the documented default, said explicitly
            "data_quality": "complete",  # likewise: incomplete actions are not stored as facts
        }
        if types:
            params["types"] = ",".join(types)
        if page_token:
            params["page_token"] = page_token
        started = time.monotonic()
        try:
            response = await self._client.get(PATH, params=params, headers=self._headers)
        except httpx.TimeoutException as exc:
            self._record(started, "transport_error", "timeout")
            raise ProviderError(
                PROVIDER_ID, ProviderErrorCategory.TRANSIENT, "request timed out"
            ) from exc
        except httpx.HTTPError as exc:
            self._record(started, "transport_error", "network")
            raise ProviderError(
                PROVIDER_ID,
                ProviderErrorCategory.TRANSIENT,
                f"network error: {type(exc).__name__}",
            ) from exc
        self._record(started, response.status_code)
        raise_for_status(response)
        return response.content

    def _record(self, started: float, status: int | str, error_type: str | None = None) -> None:
        self._metrics.request(PROVIDER_ID, status, (time.monotonic() - started) * 1000.0)
        if isinstance(status, int) and status < 400:
            self._metrics.success(PROVIDER_ID)
        else:
            self._metrics.error(
                PROVIDER_ID,
                error_type or error_type_for_status(status if isinstance(status, int) else 0),
            )


def _refused(message: str) -> ProviderError:
    return ProviderError(PROVIDER_ID, ProviderErrorCategory.INVALID_REQUEST, message)
