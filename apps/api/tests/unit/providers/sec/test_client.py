import json
from pathlib import Path

import httpx

from trading_platform.data_sources.providers.sec.client import SecEdgarProvider

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "sec"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _handle(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/files/company_tickers.json":
        return httpx.Response(200, json=_load("company_tickers.json"))
    if request.url.path == "/submissions/CIK0000320193.json":
        return httpx.Response(200, json=_load("aapl_submissions.json"))
    if request.url.path == "/api/xbrl/companyfacts/CIK0000320193.json":
        return httpx.Response(200, json=_load("aapl_companyfacts.json"))
    if request.url.path == "/cgi-bin/browse-edgar":
        return httpx.Response(
            200, text=(FIXTURES / "latest_filings_8k.xml").read_text(encoding="utf-8")
        )
    raise AssertionError(f"unexpected request: {request.url}")


def _transport() -> httpx.MockTransport:
    return httpx.MockTransport(_handle)


def test_cik_for_ticker_resolves_and_caches() -> None:
    calls = {"n": 0}

    def counting_handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _handle(request)

    with SecEdgarProvider(
        app_name="TradingResearchPlatform",
        contact_email="contact@example.com",
        transport=httpx.MockTransport(counting_handler),
    ) as provider:
        assert provider.cik_for_ticker("AAPL") == "0000320193"
        assert provider.cik_for_ticker("AAPL") == "0000320193"

    assert calls["n"] == 1, "the ticker map must be fetched once and cached"


def test_get_filings_returns_canonical_filings() -> None:
    with SecEdgarProvider(
        app_name="TradingResearchPlatform",
        contact_email="contact@example.com",
        transport=_transport(),
    ) as provider:
        filings = provider.get_filings(320193)

    assert len(filings) == 2
    assert filings[0].source == "sec_edgar"
    assert filings[0].instrument_id == "US:SEC:0000320193"


def test_discover_latest_filings_returns_canonical_filings() -> None:
    with SecEdgarProvider(
        app_name="TradingResearchPlatform",
        contact_email="contact@example.com",
        transport=_transport(),
    ) as provider:
        filings = provider.discover_latest_filings("8-K")

    assert len(filings) == 2
    assert all(f.source == "sec_edgar_rss" for f in filings)


def test_health_reports_up_when_probe_succeeds() -> None:
    with SecEdgarProvider(
        app_name="TradingResearchPlatform",
        contact_email="contact@example.com",
        transport=_transport(),
    ) as provider:
        assert provider.health().status == "UP"


def test_get_fundamental_facts_returns_canonical_facts() -> None:
    with SecEdgarProvider(
        app_name="TradingResearchPlatform",
        contact_email="contact@example.com",
        transport=_transport(),
    ) as provider:
        facts = provider.get_fundamental_facts(320193, taxonomy="us-gaap", concept="Revenues")

    assert len(facts) == 1
    assert facts[0].value == 85_000_000_000
    assert facts[0].source == "sec_companyfacts"
