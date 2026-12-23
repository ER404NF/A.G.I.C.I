"""Map raw SEC EDGAR data to canonical contracts.

Source: spec/milestones/M00.md M0.8.9 (filing-time rule): the trading
engine must never make a filing available before its historical filing
time. `observed_at` is a required argument (never defaulted) so a caller
cannot accidentally backdate/forward-date when a filing was actually
first seen by this system.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from trading_platform.data_sources.contracts import Filing, FundamentalFact
from trading_platform.data_sources.providers.sec.companyfacts import CompanyFactDatapoint
from trading_platform.data_sources.providers.sec.parser import filing_document_url
from trading_platform.data_sources.providers.sec.submissions import RecentFiling
from trading_platform.data_sources.providers.sec.ticker_map import format_cik


def _parse_utc(value: str) -> datetime:
    """Parse an ISO date/datetime string; SEC's date-only fields carry no timezone.

    A date-only filing_date/filed field is treated as midnight UTC so it
    compares consistently with the timezone-aware ingestion timestamps
    elsewhere in the canonical `Filing`/`FundamentalFact` models.
    """
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def map_filing(
    *,
    cik: int | str,
    filing: RecentFiling,
    observed_at: datetime,
) -> Filing:
    formatted_cik = format_cik(cik)
    filed_at = _parse_utc(filing.filing_date)
    accepted_at = _parse_utc(filing.accepted_at) if filing.accepted_at is not None else None
    return Filing(
        filing_id=f"SEC:{filing.accession_number}",
        instrument_id=f"US:SEC:{formatted_cik}",
        regulator="SEC",
        form_type=filing.form_type,
        # Many forms carry no report date. The filed date then stands in as an explicit placeholder
        # (as in rss.map_discovery_entry), never today's date: that would give the same filing a
        # different period_end depending on the day it happened to be ingested.
        period_end=date.fromisoformat(filing.report_date)
        if filing.report_date
        else filed_at.date(),
        filed_at=filed_at,
        first_observed_at=observed_at,
        accepted_at=accepted_at,
        accession_number=filing.accession_number,
        document_url=filing_document_url(cik, filing.accession_number, filing.primary_document),
        source="sec_edgar",
    )


def map_fundamental_fact(
    *,
    cik: int | str,
    taxonomy: str,
    concept: str,
    datapoint: CompanyFactDatapoint,
) -> FundamentalFact:
    formatted_cik = format_cik(cik)
    return FundamentalFact(
        instrument_id=f"US:SEC:{formatted_cik}",
        taxonomy=taxonomy,
        concept=concept,
        unit=datapoint.unit,
        value=datapoint.value,
        period_start=(
            date.fromisoformat(datapoint.period_start)
            if datapoint.period_start
            else date.fromisoformat(datapoint.period_end)
        ),
        period_end=date.fromisoformat(datapoint.period_end),
        filed_at=_parse_utc(datapoint.filed_at),
        form=datapoint.form,
        accession_number=datapoint.accession_number,
        source="sec_companyfacts",
    )
