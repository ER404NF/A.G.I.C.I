"""GDELT DOC 2.0 API REST client (M0.19.2 base, M0.19.3 article list, M0.19.4 domain filter).

No authentication (M0.19).
"""

from __future__ import annotations

import httpx

from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.http import ProviderHttp
from trading_platform.data_sources.providers.gdelt.models import (
    GdeltArticle,
    GdeltArticleListResponse,
)

BASE_URL = "https://api.gdeltproject.org/api/v2/doc/doc"


def build_query(query: str, *, domain: str | None = None) -> str:
    """M0.19.4: e.g. `'"Federal Reserve"' domainis:reuters.com`."""
    if domain:
        return f"{query} domainis:{domain}"
    return query


class GdeltRestClient:
    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        transport: httpx.BaseTransport | None = None,
        http: ProviderHttp | None = None,
    ) -> None:
        self._client = (
            http if http is not None else ProviderHttp(provider="gdelt", transport=transport)
        )
        self._base_url = base_url

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> GdeltRestClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        """M0.37: one article from the last 15 minutes, one request, no retry."""
        params = {
            "query": "economy",
            "mode": "artlist",
            "maxrecords": "1",
            "timespan": "15min",
            "format": "json",
        }
        return self._client.probe(self._base_url, params=params)

    def search_articles(
        self,
        query: str,
        *,
        domain: str | None = None,
        max_records: int = 100,
        timespan: str = "24h",
    ) -> list[GdeltArticle]:
        params = {
            "query": build_query(query, domain=domain),
            "mode": "artlist",
            "maxrecords": str(max_records),
            "timespan": timespan,
            "sort": "datedesc",
            "format": "json",
        }
        response = self._client.get(self._base_url, params=params)
        response.raise_for_status()
        return GdeltArticleListResponse.model_validate(response.json()).articles
