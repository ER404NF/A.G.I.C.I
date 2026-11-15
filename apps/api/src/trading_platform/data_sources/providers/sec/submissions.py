"""M0.8.4 Submission history.

Source: `https://data.sec.gov/submissions/CIK##########.json`. Provides
filing metadata: accession numbers, filing dates, report dates, form
types, and primary-document names — not filing content itself.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from trading_platform.data_sources.providers.sec.fair_access import DATA_BASE_URL, SecHttpClient
from trading_platform.data_sources.providers.sec.ticker_map import format_cik
from trading_platform.data_sources.raw_model import (
    STRICT_PROVIDER_CONFIG,
    ProviderSchemaDrift,
    RawProviderModel,
)

#: The columns M0 needs: a document without them cannot be mapped to a filing.
REQUIRED_RECENT_COLUMNS = frozenset({"accessionNumber", "filingDate", "form", "primaryDocument"})


class RecentFiling(RawProviderModel):
    """One row of the `filings.recent` parallel-array structure, already zipped together."""

    accession_number: str
    filing_date: str
    report_date: str | None = None
    accepted_at: str | None = None
    form_type: str
    primary_document: str


class Submissions(RawProviderModel):
    cik: str
    name: str
    tickers: list[str] = []
    exchanges: list[str] = []
    recent_filings: list[RecentFiling] = []


def submissions_url(cik: int | str) -> str:
    return f"{DATA_BASE_URL}/submissions/CIK{format_cik(cik)}.json"


class RecentColumns(RawProviderModel):
    """``filings.recent`` as the SEC sends it: one array per column, all the same length.

    The column set is the one SEC's EDGAR API documentation lists. It was written from that
    documentation and NOT re-read from a live response in this build (requests to the SEC wait for a
    declared contact address, OWNER-ACTIONS #1). A column that is not here raises
    ``ProviderSchemaDrift`` naming it, so the list is corrected deliberately instead of the new
    column being dropped unseen.
    """

    model_config = STRICT_PROVIDER_CONFIG

    accessionNumber: list[str]  # noqa: N815 - the SEC's own keys
    filingDate: list[str]  # noqa: N815
    reportDate: list[str] = []  # noqa: N815
    acceptanceDateTime: list[str] = []  # noqa: N815
    act: list[str] = []
    form: list[str]
    fileNumber: list[str] = []  # noqa: N815
    filmNumber: list[str] = []  # noqa: N815
    items: list[str] = []
    core_type: list[str] = []
    size: list[int] = []
    isXBRL: list[int] = []  # noqa: N815
    isInlineXBRL: list[int] = []  # noqa: N815
    primaryDocument: list[str]  # noqa: N815
    primaryDocDescription: list[str] = []  # noqa: N815


def _zip_recent_filings(recent: dict[str, Any]) -> list[RecentFiling]:
    """SEC returns `filings.recent` as parallel arrays; zip them into row objects.

    The arrays are validated as a whole first: every column is typed, no column is unknown, the
    required columns exist, and every column that is present has the same length. A shorter array
    used to be read as "no value" for the missing rows, which would hide a truncated response.
    """

    try:
        columns = RecentColumns.model_validate(recent)
    except ValidationError as exc:
        raise ProviderSchemaDrift("sec_edgar", "submissions.filings.recent", exc) from None
    count = len(columns.accessionNumber)
    ragged = {
        name: len(values)
        for name, values in columns
        if (values or name in REQUIRED_RECENT_COLUMNS) and len(values) != count
    }
    if ragged:
        listed = ", ".join(f"{name}={length}" for name, length in sorted(ragged.items()))
        raise ValueError(
            "sec_edgar submissions.filings.recent has columns of unequal length "
            f"(accessionNumber={count}; {listed})"
        )

    def column(values: list[str], i: int) -> str | None:
        return (values[i] or None) if values else None

    return [
        RecentFiling(
            accession_number=columns.accessionNumber[i],
            filing_date=columns.filingDate[i],
            report_date=column(columns.reportDate, i),
            accepted_at=column(columns.acceptanceDateTime, i),
            form_type=columns.form[i],
            primary_document=columns.primaryDocument[i],
        )
        for i in range(count)
    ]


def parse_submissions(payload: dict) -> Submissions:
    recent = payload.get("filings", {}).get("recent", {})
    return Submissions(
        cik=format_cik(payload["cik"]),
        name=payload["name"],
        tickers=payload.get("tickers", []),
        exchanges=payload.get("exchanges", []),
        recent_filings=_zip_recent_filings(recent),
    )


def fetch_submissions(http_client: SecHttpClient, cik: int | str) -> Submissions:
    return parse_submissions(http_client.get_json(submissions_url(cik)))
