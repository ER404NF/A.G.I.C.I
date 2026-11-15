import pytest

from trading_platform.data_sources.providers.sec.parser import filing_document_url


def test_filing_document_url_strips_leading_zeros_and_dashes() -> None:
    url = filing_document_url(320193, "0000320193-26-000010", "aapl-20260630.htm")
    assert url == (
        "https://www.sec.gov/Archives/edgar/data/320193/000032019326000010/aapl-20260630.htm"
    )


@pytest.mark.parametrize("accession,document", [("", "doc.htm"), ("0000320193-26-000010", "")])
def test_filing_document_url_rejects_empty_fields(accession: str, document: str) -> None:
    with pytest.raises(ValueError):
        filing_document_url(320193, accession, document)
