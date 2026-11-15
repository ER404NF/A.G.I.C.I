"""Alpaca's U.S. market calendar (Trading API), the source of ``market_sessions`` (CLOSEOUT 04-12).

Built from Alpaca's own documentation, read on 2026-11-05 ("Get US Market Calendar"):
``GET https://paper-api.alpaca.markets/v2/calendar`` with ``start`` and ``end`` (the first and last
date, BOTH INCLUSIVE) and ``date_type`` (``TRADING`` by default: the dates are trading dates). It
"serves the full list of market days from 1970 to 2029". The answer is an array of
``{date, open, close, session_open, session_close, settlement_date}`` where ``open`` / ``close`` are
``HH:MM`` and ``session_open`` / ``session_close`` are ``HHMM``; the response headers
``X-RateLimit-*`` state the per-minute quota. 400, 429 and 500 are the documented failures.

Two things the documentation does not settle, written down instead of guessed:

* the page types ``start`` and ``end`` as ``date-time`` but describes them as dates; this client
  sends plain ``YYYY-MM-DD`` dates, the exact meaning it needs. The first live call confirms or
  corrects that (the opt-in live test checks that every returned day lies inside the requested
  range);
* it does not name the time zone of ``open`` / ``close``; they are the New York exchange's hours
  (09:30 and 16:00 on an ordinary day), which is what ``parse_alpaca_calendar`` converts from.

The keys travel only in the documented header pair to this one fixed host. This client has never
called the real service (it needs the owner's keys, OWNER-ACTIONS 2).
"""

from __future__ import annotations

import time
from datetime import date

import httpx

from trading_platform.data_sources.metrics import (
    DEFAULT_METRICS,
    DataMetrics,
    error_type_for_status,
)
from trading_platform.marketdata.providers.alpaca_rest import raise_for_status
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

#: its own metrics label: the calendar is served by a different host than the market data
PROVIDER_ID = "alpaca_calendar"
BASE_URL = "https://paper-api.alpaca.markets"
CALENDAR_PATH = "/v2/calendar"
DEFAULT_TIMEOUT_SECONDS = 20.0
#: "from 1970 to 2029": the documented span; a request outside it is refused before any call
DOCUMENTED_FIRST_DATE = date(1970, 1, 1)
DOCUMENTED_LAST_DATE = date(2029, 12, 31)


class AlpacaCalendarClient:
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
        return "AlpacaCalendarClient()"

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def fetch(self, start: date, end: date) -> bytes:
        """The raw answer for the trading days from ``start`` to ``end`` inclusive, for
        ``parse_alpaca_calendar``. A range outside the documented 1970-2029 span is refused."""

        if start > end:
            raise _refused("the range is reversed (start is after end)")
        if start < DOCUMENTED_FIRST_DATE or end > DOCUMENTED_LAST_DATE:
            raise _refused(
                f"Alpaca documents the calendar from {DOCUMENTED_FIRST_DATE.year} to "
                f"{DOCUMENTED_LAST_DATE.year}"
            )
        started = time.monotonic()
        try:
            response = await self._client.get(
                CALENDAR_PATH,
                params={"start": start.isoformat(), "end": end.isoformat()},
                headers=self._headers,
            )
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
        raise_for_status(response)  # the same documented statuses as the bars endpoint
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
