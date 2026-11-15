from datetime import UTC, date, datetime
from pathlib import Path

import httpx

from trading_platform.data_sources.providers.sec.fair_access import SecHttpClient
from trading_platform.data_sources.providers.sec.rss import (
    fetch_latest_filings,
    latest_filings_url,
    map_discovery_entry,
    parse_latest_filings,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "sec"


def test_latest_filings_url_matches_the_confirmed_pattern() -> None:
    url = latest_filings_url("8-K", count=10)
    assert url == (
        "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K"
        "&company=&dateb=&owner=include&count=10&output=atom"
    )


def test_parse_latest_filings_reads_both_entries() -> None:
    atom_text = (FIXTURES / "latest_filings_8k.xml").read_text(encoding="utf-8")
    entries = parse_latest_filings(atom_text)

    assert len(entries) == 2
    first = entries[0]
    assert first.form_type == "8-K"
    assert first.company_name == "Fly-E Group, Inc."
    assert first.cik == "0001975940"
    assert first.accession_number == "0001213900-26-099368"
    assert first.filed_date == date(2026, 9, 11)
    assert first.index_url.endswith("0001213900-26-099368-index.htm")


def test_map_discovery_entry_produces_a_valid_canonical_filing() -> None:
    atom_text = (FIXTURES / "latest_filings_8k.xml").read_text(encoding="utf-8")
    entry = parse_latest_filings(atom_text)[0]
    filing = map_discovery_entry(entry, first_observed_at=datetime(2026, 9, 11, 18, tzinfo=UTC))

    assert filing.filing_id == "SEC:0001213900-26-099368"
    assert filing.source == "sec_edgar_rss"
    assert filing.instrument_id == "US:SEC:0001975940"


def test_fetch_latest_filings_uses_the_sec_http_client() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "action=getcurrent" in str(request.url)
        assert request.headers["User-Agent"] == "TradingResearchPlatform contact@example.com"
        return httpx.Response(
            200, text=(FIXTURES / "latest_filings_8k.xml").read_text(encoding="utf-8")
        )

    with SecHttpClient(
        app_name="TradingResearchPlatform",
        contact_email="contact@example.com",
        transport=httpx.MockTransport(handler),
    ) as http_client:
        entries = fetch_latest_filings(http_client, "8-K")

    assert len(entries) == 2
