"""M0.8.8 Raw filing retrieval.

Once the CIK and accession number are known, this builds the SEC document
URL to store alongside the raw filing. Never parse financial values from
rendered HTML when the required XBRL fact already exists
(spec/milestones/M00.md M0.8.8) — this module only locates the document,
it never scrapes it.
"""

from __future__ import annotations

from trading_platform.data_sources.providers.sec.fair_access import WWW_BASE_URL
from trading_platform.data_sources.providers.sec.ticker_map import format_cik


def filing_document_url(cik: int | str, accession_number: str, primary_document: str) -> str:
    """EDGAR Archives URL convention: /Archives/edgar/data/{cik}/{accession-no-dashes}/{doc}."""
    if not accession_number or not primary_document:
        raise ValueError("accession_number and primary_document must not be empty")
    cik_no_leading_zeros = str(int(format_cik(cik)))
    accession_no_dashes = accession_number.replace("-", "")
    return (
        f"{WWW_BASE_URL}/Archives/edgar/data/"
        f"{cik_no_leading_zeros}/{accession_no_dashes}/{primary_document}"
    )
