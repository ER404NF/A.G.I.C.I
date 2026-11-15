"""Filing identity, timestamps and archive URLs (M8.3, M8.5-M8.7, M8.13).

A filing is keyed by its accession number, never by ``(CIK, form, filing_date)``. The dashed and
the compact (archive path) forms are two spellings of one key. Filing date, acceptance timestamp
and report period end are three different things and stay three different fields: only
``accepted_at`` says when the market could first see the filing (M8.7).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime

SEC_ARCHIVE_BASE = "https://www.sec.gov/Archives/edgar/data"

# M8.5: the forms v1 ingests. Others are preserved and flagged, never silently dropped.
V1_FORMS = frozenset(
    {"10-K", "10-K/A", "10-Q", "10-Q/A", "8-K", "8-K/A", "20-F", "20-F/A", "6-K", "40-F"}
)
AMENDMENT_SUFFIX = "/A"

_ACCESSION = re.compile(r"^(\d{10})-(\d{2})-(\d{6})$")
_COMPACT = re.compile(r"^\d{18}$")
_FILENAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")


class FilingIdentityError(ValueError):
    """A CIK, accession number, filename or timestamp is not in an accepted form."""


def normalize_cik(value: int | str) -> str:
    """The 10-digit, zero-padded CIK (M8.3/M8.4). Rejects anything that is not a plain number."""

    text = str(value).strip()
    if isinstance(value, bool) or not text.isascii() or not text.isdigit():
        raise FilingIdentityError(f"a CIK is a number, got {value!r}")
    if len(text) > 10 or int(text) == 0:
        raise FilingIdentityError(f"a CIK is 1-10 digits and not zero, got {value!r}")
    return text.zfill(10)


@dataclass(frozen=True)
class Accession:
    dashed: str  # 0000320193-26-000123, the canonical key
    compact: str  # 000032019326000123, the archive-path form

    @property
    def filer_id(self) -> str:
        return self.dashed[:10]

    @property
    def year(self) -> int:
        return 2000 + int(self.dashed[11:13])


def parse_accession(value: str) -> Accession:
    """Accepts either spelling and returns both."""

    text = value.strip()
    if _ACCESSION.match(text):
        return Accession(dashed=text, compact=text.replace("-", ""))
    if _COMPACT.match(text):
        return Accession(dashed=f"{text[:10]}-{text[10:12]}-{text[12:]}", compact=text)
    raise FilingIdentityError(f"not an accession number: {value!r}")


def sec_archive_dir(cik: int | str, accession: str) -> str:
    """The one place an EDGAR archive folder URL is built (M8.13). The archive path uses the CIK
    WITHOUT leading zeros and the accession WITHOUT dashes."""

    acc = parse_accession(accession)
    return f"{SEC_ARCHIVE_BASE}/{int(normalize_cik(cik))}/{acc.compact}/"


def sec_document_url(cik: int | str, accession: str, filename: str) -> str:
    """A document inside that folder. The filename must be a plain name: a path, a traversal
    segment or a scheme is refused so a hostile metadata value can never redirect a fetch."""

    if not _FILENAME.match(filename) or ".." in filename:
        raise FilingIdentityError(f"not a plain filing filename: {filename!r}")
    return f"{sec_archive_dir(cik, accession)}{filename}"


def parse_acceptance(value: str) -> datetime:
    """SEC ``acceptanceDateTime`` (e.g. ``2026-08-01T16:30:00.000Z``) as an aware UTC instant.
    A value without a zone is refused rather than assumed to be UTC or Eastern."""

    text = value.strip()
    if not text.endswith("Z") and "+" not in text[10:] and "-" not in text[10:]:
        raise FilingIdentityError(f"acceptance time has no time zone: {value!r}")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise FilingIdentityError(f"not a timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise FilingIdentityError(f"acceptance time has no time zone: {value!r}")
    return parsed.astimezone(UTC)


def parse_sec_date(value: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise FilingIdentityError(f"not a date: {value!r}") from exc


def is_amendment_form(form_type: str) -> bool:
    return form_type.endswith(AMENDMENT_SUFFIX)


def base_form(form_type: str) -> str:
    """``10-K/A`` -> ``10-K``."""

    return form_type[: -len(AMENDMENT_SUFFIX)] if is_amendment_form(form_type) else form_type


@dataclass(frozen=True)
class FilingRecord:
    """One filing's metadata as the regulator published it (M8.55)."""

    cik: str
    accession: Accession
    form_type: str
    filed_date: date
    accepted_at: datetime | None  # None when the source did not give one; never invented
    report_period_end: date | None
    primary_document: str | None
    items: str | None  # 8-K item numbers as reported
    is_xbrl: bool | None
    is_inline_xbrl: bool | None

    @property
    def in_v1_scope(self) -> bool:
        return self.form_type in V1_FORMS

    @property
    def is_amendment(self) -> bool:
        return is_amendment_form(self.form_type)

    def primary_document_url(self) -> str | None:
        if self.primary_document is None:
            return None
        return sec_document_url(self.cik, self.accession.dashed, self.primary_document)
