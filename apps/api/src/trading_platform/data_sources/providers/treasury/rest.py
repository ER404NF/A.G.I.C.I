"""Treasury CSV download (M0.14). No authentication required."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx

from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import ProviderHttp

BASE_URL = "https://home.treasury.gov"


def yield_curve_csv_url(year: int) -> str:
    return (
        f"{BASE_URL}/resource-center/data-chart-center/interest-rates/"
        f"daily-treasury-rates.csv/{year}/all"
        f"?type=daily_treasury_yield_curve&field_tdr_date_value={year}&page&_format=csv"
    )


class TreasuryRestClient:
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
            else ProviderHttp(provider="us_treasury", base_url=base_url, transport=transport)
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> TreasuryRestClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self, *, year: int | None = None) -> ProviderHealth:
        """M0.37: the current year's curve file (the smallest the source offers), no retry."""
        probe_year = year if year is not None else datetime.now(UTC).year
        return self._client.probe(yield_curve_csv_url(probe_year).removeprefix(BASE_URL))

    def get_yield_curve_csv(self, year: int) -> str:
        url = yield_curve_csv_url(year).removeprefix(BASE_URL)
        response = self._client.get(url)
        response.raise_for_status()
        return response.text
