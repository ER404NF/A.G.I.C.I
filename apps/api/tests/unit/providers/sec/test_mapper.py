from datetime import UTC, datetime

import pytest

from trading_platform.data_sources.providers.sec.companyfacts import CompanyFactDatapoint
from trading_platform.data_sources.providers.sec.mapper import map_filing, map_fundamental_fact
from trading_platform.data_sources.providers.sec.submissions import RecentFiling


def test_map_filing_produces_a_valid_canonical_filing() -> None:
    filing = RecentFiling(
        accession_number="0000320193-26-000010",
        filing_date="2026-08-01",
        report_date="2026-06-30",
        accepted_at="2026-08-01T16:30:00.000Z",
        form_type="10-Q",
        primary_document="aapl-20260630.htm",
    )
    canonical = map_filing(
        cik=320193,
        filing=filing,
        observed_at=datetime(2026, 8, 1, 16, 30, 5, tzinfo=UTC),
    )
    assert canonical.filing_id == "SEC:0000320193-26-000010"
    assert canonical.instrument_id == "US:SEC:0000320193"
    assert canonical.source == "sec_edgar"
    assert canonical.document_url.endswith("aapl-20260630.htm")


def test_map_filing_rejects_observation_before_filing_time() -> None:
    """The M0.8.9 filing-time rule is enforced by the canonical Filing model itself."""
    filing = RecentFiling(
        accession_number="0000320193-26-000010",
        filing_date="2026-08-01",
        report_date="2026-06-30",
        accepted_at=None,
        form_type="10-Q",
        primary_document="aapl-20260630.htm",
    )
    with pytest.raises(ValueError, match="first_observed_at"):
        map_filing(
            cik=320193,
            filing=filing,
            observed_at=datetime(2026, 7, 1, tzinfo=UTC),  # before filing_date
        )


def test_map_fundamental_fact_produces_a_valid_canonical_fact() -> None:
    dp = CompanyFactDatapoint(
        value=85_000_000_000,
        unit="USD",
        period_start="2026-04-01",
        period_end="2026-06-30",
        filed_at="2026-08-01",
        form="10-Q",
        accession_number="0000320193-26-000010",
    )
    fact = map_fundamental_fact(cik=320193, taxonomy="us-gaap", concept="Revenues", datapoint=dp)
    assert fact.instrument_id == "US:SEC:0000320193"
    assert fact.value == 85_000_000_000
    assert fact.source == "sec_companyfacts"
