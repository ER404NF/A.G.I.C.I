import json
from pathlib import Path

import httpx

from trading_platform.data_sources.providers.sec.fair_access import SecHttpClient
from trading_platform.data_sources.providers.sec.funds import (
    FORM_N_PORT_DATASETS_PAGE_URL,
    FUND_TICKER_MAP_URL,
    MUTUAL_FUND_PROSPECTUS_RISKRETURN_PAGE_URL,
    fetch_fund_ticker_map,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "sec"


def test_dataset_page_urls_point_at_sec_gov() -> None:
    assert FUND_TICKER_MAP_URL == "https://www.sec.gov/files/company_tickers_mf.json"
    assert MUTUAL_FUND_PROSPECTUS_RISKRETURN_PAGE_URL.startswith("https://www.sec.gov/")
    assert FORM_N_PORT_DATASETS_PAGE_URL.startswith("https://www.sec.gov/")


def test_fetch_fund_ticker_map_parses_the_same_shape_as_company_tickers() -> None:
    payload = json.loads((FIXTURES / "company_tickers.json").read_text(encoding="utf-8"))

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/files/company_tickers_mf.json"
        return httpx.Response(200, json=payload)

    with SecHttpClient(
        app_name="TradingResearchPlatform",
        contact_email="contact@example.com",
        transport=httpx.MockTransport(handler),
    ) as http_client:
        fund_map = fetch_fund_ticker_map(http_client)

    assert fund_map.cik_for_ticker("AAPL") == "0000320193"
