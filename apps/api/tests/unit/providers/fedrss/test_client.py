from pathlib import Path

import httpx
import pytest

from trading_platform.data_sources.providers.fedrss.client import FedRssNewsProvider
from trading_platform.data_sources.providers.fedrss.rest import FedRssClient

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "fedrss"


def test_get_feed_items_returns_canonical_news_items() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/feeds/press_monetary.xml"
        xml_text = (FIXTURES / "press_monetary.xml").read_text(encoding="utf-8")
        return httpx.Response(200, text=xml_text)

    rest_client = FedRssClient(transport=httpx.MockTransport(handler))
    with FedRssNewsProvider(rest_client=rest_client) as provider:
        items = provider.get_feed_items("press_monetary")

    assert len(items) == 2
    assert all(i.source == "federal_reserve" for i in items)


def test_get_feed_rejects_unknown_feed_name() -> None:
    rest_client = FedRssClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text=""))
    )
    with pytest.raises(ValueError, match="unknown"):
        rest_client.get_feed("not_a_real_feed")
