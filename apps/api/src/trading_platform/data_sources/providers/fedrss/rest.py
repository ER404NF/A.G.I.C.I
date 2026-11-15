"""Fed RSS feed fetcher. No authentication (M0.20)."""

from __future__ import annotations

import httpx

from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import ProviderHttp

BASE_URL = "https://www.federalreserve.gov"

#: Confirmed live 2026-09-13 against https://www.federalreserve.gov/feeds/feeds.htm
FEED_PATHS = {
    "press_all": "/feeds/press_all.xml",
    "press_monetary": "/feeds/press_monetary.xml",
    "press_other": "/feeds/press_other.xml",
    "speeches": "/feeds/speeches.xml",
    "testimony": "/feeds/testimony.xml",
    "policy_rates": "/feeds/prates.xml",
    "h15_selected_interest_rates": "/feeds/h15.xml",
}


class FedRssClient:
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
            else ProviderHttp(provider="federal_reserve", base_url=base_url, transport=transport)
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> FedRssClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        """M0.37: the monetary-policy feed, one request, no retry."""
        return self._client.probe(FEED_PATHS["press_monetary"])

    def get_feed(self, feed_name: str) -> str:
        try:
            path = FEED_PATHS[feed_name]
        except KeyError:
            raise ValueError(f"unknown Fed RSS feed: {feed_name!r}") from None
        response = self._client.get(path)
        response.raise_for_status()
        return response.text
