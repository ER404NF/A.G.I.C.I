"""M0.21 SEC real-time-ish filing discovery.

For new filings: (1) this module — SEC latest-filings Atom feed for
discovery; (2) `submissions.py` (M0.8.4) for normalized metadata;
(3) `companyfacts.py`/`parser.py` (M0.8.5/M0.8.8) for content. This feed
is discovery only — its `document_url` points at the filing's *index*
page, not the primary document; resolve that separately via the
submissions API. Fair-access rules (M0.8.2/M0.8.11) still apply; do not
poll individual company pages every second (M0.21).

Note (task-packet gap): `spec/tasks/M00/` has no task packet for M0.21 —
same pattern as M0.12/M0.13/M0.14-main/M0.16/M0.17/M0.20 (seven confirmed
gaps now). Implemented anyway per AGENTS.md.

Reverified live 2026-09-13: fetched
`https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&company=&dateb=&owner=include&count=10&output=atom`
directly and confirmed the real Atom entry shape: `title` ("{FORM} -
{Company Name} ({CIK}) (Filer)"), `link` (index page), `summary`
(HTML-escaped, containing "Filed:", "AccNo:", "Size:"), `updated`,
`category term="{form}"`, `id`
("urn:tag:sec.gov,2008:accession-number={accession}").
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from xml.etree import ElementTree

from trading_platform.data_sources.contracts import Filing
from trading_platform.data_sources.providers.sec.fair_access import WWW_BASE_URL, SecHttpClient
from trading_platform.data_sources.providers.sec.ticker_map import format_cik

ATOM_NS = "{http://www.w3.org/2005/Atom}"

_TITLE_RE = re.compile(r"^(?P<form>\S+) - (?P<name>.+) \((?P<cik>\d+)\) \(Filer\)$")
_ACCESSION_RE = re.compile(r"accession-number=([\d-]+)$")
_FILED_RE = re.compile(r"Filed:</b>\s*(\d{4}-\d{2}-\d{2})")


def latest_filings_url(form_type: str, *, count: int = 40) -> str:
    return (
        f"{WWW_BASE_URL}/cgi-bin/browse-edgar?action=getcurrent&type={form_type}"
        f"&company=&dateb=&owner=include&count={count}&output=atom"
    )


@dataclass
class SecLatestFilingEntry:
    form_type: str
    company_name: str
    cik: str
    accession_number: str
    index_url: str
    filed_date: date


def parse_latest_filings(atom_text: str) -> list[SecLatestFilingEntry]:
    root = ElementTree.fromstring(atom_text)  # noqa: S314 - trusted, first-party source (sec.gov)
    entries: list[SecLatestFilingEntry] = []
    for entry_el in root.findall(f"{ATOM_NS}entry"):
        title = (entry_el.findtext(f"{ATOM_NS}title") or "").strip()
        title_match = _TITLE_RE.match(title)
        if not title_match:
            continue  # skip anything not matching the documented title shape

        link_el = entry_el.find(f"{ATOM_NS}link")
        index_url = link_el.get("href", "") if link_el is not None else ""

        entry_id = (entry_el.findtext(f"{ATOM_NS}id") or "").strip()
        accession_match = _ACCESSION_RE.search(entry_id)
        if not accession_match:
            continue

        summary = entry_el.findtext(f"{ATOM_NS}summary") or ""
        filed_match = _FILED_RE.search(summary)
        if not filed_match:
            continue

        entries.append(
            SecLatestFilingEntry(
                form_type=title_match.group("form"),
                company_name=title_match.group("name"),
                cik=format_cik(title_match.group("cik")),
                accession_number=accession_match.group(1),
                index_url=index_url,
                filed_date=date.fromisoformat(filed_match.group(1)),
            )
        )
    return entries


def map_discovery_entry(entry: SecLatestFilingEntry, *, first_observed_at: datetime) -> Filing:
    """`period_end` is set to the filed date as a placeholder: this discovery
    feed carries no reporting-period information. Callers wanting the real
    reporting period should resolve it via `submissions.py` (M0.8.4)."""
    filed_at = datetime(
        entry.filed_date.year, entry.filed_date.month, entry.filed_date.day, tzinfo=UTC
    )
    return Filing(
        filing_id=f"SEC:{entry.accession_number}",
        instrument_id=f"US:SEC:{entry.cik}",
        regulator="SEC",
        form_type=entry.form_type,
        period_end=entry.filed_date,
        filed_at=filed_at,
        first_observed_at=first_observed_at,
        accession_number=entry.accession_number,
        document_url=entry.index_url,
        source="sec_edgar_rss",
    )


def fetch_latest_filings(
    http_client: SecHttpClient, form_type: str, *, count: int = 40
) -> list[SecLatestFilingEntry]:
    atom_text = http_client.get_text(latest_filings_url(form_type, count=count))
    return parse_latest_filings(atom_text)
