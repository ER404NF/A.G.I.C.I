"""Alpaca's asset list (Trading API), the source of the provider mapping of U.S. equities (CLOSEOUT
03-02).

Built from Alpaca's own documentation, read on 2026-11-06 (docs.alpaca.markets, "Get all assets",
"Working with /assets"): ``GET https://paper-api.alpaca.markets/v2/assets`` answers a JSON array of
assets "sorted by asset class, exchange and symbol". Query parameters: ``status`` (all statuses by
default), ``asset_class`` ("Defaults to us_equity"), ``exchange`` (comma-separated: AMEX, ARCA,
BATS, NYSE, NASDAQ, NYSEARCA, OTC, TXSE, INDEX) and ``attributes``. Authentication is the same
``APCA-API-KEY-ID`` / ``APCA-API-SECRET-KEY`` header pair. The page does not state a page size, a
number of assets, a rate limit, how a share class is spelled (dot or slash) or how a symbol change
is handled; none of that is assumed here.

The keys travel only in the documented header pair to this one fixed host. This client has never
called the real service (it needs the owner's keys, OWNER-ACTIONS 2).
"""

from __future__ import annotations

import time

import httpx

from trading_platform.data_sources.metrics import (
    DEFAULT_METRICS,
    DataMetrics,
    error_type_for_status,
)
from trading_platform.marketdata.providers.alpaca_rest import raise_for_status
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

PROVIDER_ID = "alpaca_assets"  # its own metrics label
BASE_URL = "https://paper-api.alpaca.markets"
PATH = "/v2/assets"
DEFAULT_TIMEOUT_SECONDS = 60.0  # the whole list in one answer
ASSET_CLASSES = frozenset({"us_equity"})  # the only class this build maps


class AlpacaAssetsClient:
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
        return "AlpacaAssetsClient()"

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def fetch(self, asset_class: str = "us_equity") -> bytes:
        """The raw answer (every status) for one asset class, for ``parse_alpaca_assets``."""

        if asset_class not in ASSET_CLASSES:
            raise ProviderError(
                PROVIDER_ID,
                ProviderErrorCategory.INVALID_REQUEST,
                f"asset class {asset_class!r} is not mapped by this build",
            )
        started = time.monotonic()
        try:
            response = await self._client.get(
                PATH, params={"asset_class": asset_class}, headers=self._headers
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
