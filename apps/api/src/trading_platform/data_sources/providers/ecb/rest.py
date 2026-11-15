"""ECB Data Portal REST client (M0.15.2-M0.15.5). No authentication documented."""

from __future__ import annotations

from datetime import date

import httpx

from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import ProviderHttp

BASE_URL = "https://data-api.ecb.europa.eu/service"


def daily_fx_url(
    currencies: list[str],
    *,
    start_period: date | None = None,
    end_period: date | None = None,
) -> str:
    """M0.15.3/M0.15.5: e.g. D.USD.EUR.SP00.A or D.USD+GBP+JPY.EUR.SP00.A."""
    if not currencies:
        raise ValueError("currencies must not be empty")
    series_key = f"D.{'+'.join(currencies)}.EUR.SP00.A"
    url = f"{BASE_URL}/data/EXR/{series_key}?format=jsondata"
    if start_period is not None:
        url += f"&startPeriod={start_period.isoformat()}"
    if end_period is not None:
        url += f"&endPeriod={end_period.isoformat()}"
    return url


class EcbRestClient:
    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        http: ProviderHttp | None = None,
    ) -> None:
        self._client = (
            http if http is not None else ProviderHttp(provider="ecb", transport=transport)
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> EcbRestClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        """M0.37: the newest USD/EUR observation (`lastNObservations`, documented), no retry."""
        return self._client.probe(
            f"{BASE_URL}/data/EXR/D.USD.EUR.SP00.A?format=jsondata&lastNObservations=1"
        )

    def get_daily_fx(
        self,
        currencies: list[str],
        *,
        start_period: date | None = None,
        end_period: date | None = None,
    ) -> dict:
        url = daily_fx_url(currencies, start_period=start_period, end_period=end_period)
        response = self._client.get(url)
        response.raise_for_status()
        return response.json()
