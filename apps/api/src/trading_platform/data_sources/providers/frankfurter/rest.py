"""Frankfurter v2 REST client. No authentication (M0.16)."""

from __future__ import annotations

from datetime import date

import httpx

from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import ProviderHttp
from trading_platform.data_sources.providers.frankfurter.models import FrankfurterRate

BASE_URL = "https://api.frankfurter.dev/v2"


class FrankfurterRestClient:
    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        http: ProviderHttp | None = None,
    ) -> None:
        self._client = (
            http
            if http is not None
            else ProviderHttp(provider="frankfurter", base_url=base_url, transport=transport)
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> FrankfurterRestClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        """M0.37: one currency pair, no retry."""
        return self._client.probe("/rate/EUR/USD")

    def get_all_rates(self, *, base: str) -> list[FrankfurterRate]:
        """`GET /v2/rates?base=...` — a flat array, one entry per quote currency."""
        response = self._client.get("/rates", params={"base": base})
        response.raise_for_status()
        return [FrankfurterRate.model_validate(row) for row in response.json()]

    def get_rate(self, base: str, quote: str, *, as_of: date | None = None) -> FrankfurterRate:
        """`GET /v2/rate/{base}/{quote}`, optionally `?date=YYYY-MM-DD`."""
        params = {"date": as_of.isoformat()} if as_of is not None else {}
        response = self._client.get(f"/rate/{base}/{quote}", params=params)
        response.raise_for_status()
        return FrankfurterRate.model_validate(response.json())
