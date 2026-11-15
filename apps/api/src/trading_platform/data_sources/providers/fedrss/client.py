"""Fed RSS provider facade, composing `rest.py` + `parser.py` + `mapper.py`."""

from __future__ import annotations

from datetime import UTC, datetime

from trading_platform.data_sources.contracts import NewsEventItem
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.providers.fedrss.mapper import map_item
from trading_platform.data_sources.providers.fedrss.parser import parse_feed
from trading_platform.data_sources.providers.fedrss.rest import FedRssClient

__all__ = ["FedRssNewsProvider"]


class FedRssNewsProvider:
    def __init__(self, *, rest_client: FedRssClient | None = None) -> None:
        self._rest = rest_client or FedRssClient()

    def close(self) -> None:
        self._rest.close()

    def __enter__(self) -> FedRssNewsProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def health(self) -> ProviderHealth:
        return self._rest.health()

    def get_feed_items(self, feed_name: str) -> list[NewsEventItem]:
        xml_text = self._rest.get_feed(feed_name)
        items = parse_feed(xml_text)
        ingested_at = datetime.now(UTC)
        return [
            map_item(item, first_seen_at=ingested_at, ingested_at=ingested_at) for item in items
        ]
