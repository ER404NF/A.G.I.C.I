import json
from pathlib import Path

import httpx

from trading_platform.data_sources.providers.gdelt.rest import GdeltRestClient, build_query

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "gdelt"


def test_build_query_appends_domain_filter_per_m0194() -> None:
    assert build_query('"Federal Reserve"', domain="reuters.com") == (
        '"Federal Reserve" domainis:reuters.com'
    )


def test_build_query_without_domain_is_unchanged() -> None:
    assert build_query("Apple") == "Apple"


def test_search_articles_sends_expected_params_and_parses_fixture() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.url.params)
        payload = json.loads((FIXTURES / "apple_articles.json").read_text(encoding="utf-8"))
        return httpx.Response(200, json=payload)

    client = GdeltRestClient(transport=httpx.MockTransport(handler))
    articles = client.search_articles("Apple", max_records=50, timespan="1week")

    assert seen["mode"] == "artlist"
    assert seen["maxrecords"] == "50"
    assert seen["timespan"] == "1week"
    assert seen["format"] == "json"
    assert len(articles) == 2
