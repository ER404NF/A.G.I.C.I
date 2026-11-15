import json
from pathlib import Path

import httpx

from trading_platform.data_sources.providers.gdelt.client import GdeltNewsProvider
from trading_platform.data_sources.providers.gdelt.rest import GdeltRestClient

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "gdelt"


def test_search_articles_returns_canonical_news_items() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads((FIXTURES / "apple_articles.json").read_text(encoding="utf-8"))
        return httpx.Response(200, json=payload)

    rest_client = GdeltRestClient(transport=httpx.MockTransport(handler))
    with GdeltNewsProvider(rest_client=rest_client) as provider:
        items = provider.search_articles("Apple")

    assert len(items) == 2
    assert all(i.source == "gdelt" for i in items)


def test_search_articles_deduplicates_by_normalized_url() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "articles": [
                    {
                        "url": "https://example.com/a?utm_source=x",
                        "title": "Headline",
                        "seendate": "20260719T004500Z",
                        "domain": "example.com",
                        "language": "English",
                    },
                    {
                        "url": "https://example.com/a?utm_source=y",
                        "title": "Headline (reprint)",
                        "seendate": "20260719T004600Z",
                        "domain": "example.com",
                        "language": "English",
                    },
                ]
            },
        )

    rest_client = GdeltRestClient(transport=httpx.MockTransport(handler))
    with GdeltNewsProvider(rest_client=rest_client) as provider:
        items = provider.search_articles("Apple")

    assert len(items) == 1  # same normalized URL despite different utm_source
