"""GDELT provider facade, composing `rest.py` + `mapper.py` + `dedup.py`."""

from __future__ import annotations

from datetime import UTC, datetime

from trading_platform.data_sources.contracts import NewsEventItem
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.providers.gdelt.mapper import map_article
from trading_platform.data_sources.providers.gdelt.rest import GdeltRestClient

__all__ = ["GdeltNewsProvider"]


class GdeltNewsProvider:
    def __init__(self, *, rest_client: GdeltRestClient | None = None) -> None:
        self._rest = rest_client or GdeltRestClient()

    def close(self) -> None:
        self._rest.close()

    def __enter__(self) -> GdeltNewsProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        return self._rest.health()

    def search_articles(
        self,
        query: str,
        *,
        domain: str | None = None,
        max_records: int = 100,
        timespan: str = "24h",
    ) -> list[NewsEventItem]:
        articles = self._rest.search_articles(
            query, domain=domain, max_records=max_records, timespan=timespan
        )
        ingested_at = datetime.now(UTC)
        seen_keys: set[str] = set()
        items: list[NewsEventItem] = []
        for article in articles:
            item = map_article(article, first_seen_at=ingested_at, ingested_at=ingested_at)
            if item.event_id in seen_keys:
                continue  # M0.19.5: primary SHA256(normalized_url) dedup
            seen_keys.add(item.event_id)
            items.append(item)
        return items
