"""KAP BIST-companies snapshot parser (M3.2.8, M3.13 "KAP manual snapshot").

Default mode is MANUAL_SNAPSHOT: a person saves the official page (HTML) or copies the table
into the normalized CSV, and this parser reads it. Nothing here fetches anything. The input is
untrusted: HTML is parsed as DATA with the standard-library parser (no scripts run, nothing is
rendered), an error/challenge page or a page without the expected table fails closed, and Turkish
letters are preserved exactly (only derived search keys are folded, elsewhere).

Normalized CSV minimum (spec M3.13)::

    code,company_name,province,audit_company

Coverage caveat: the KAP page is a company/current-code directory, NOT a guarantee of every
tradable security class or structured instrument.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from html.parser import HTMLParser

from trading_platform.instruments.normalization import fold_turkish
from trading_platform.instruments.parsers.common import (
    NotADataFileError,
    ParseResult,
    ParseWarning,
    SchemaMismatchError,
)

KAP_PARSER_ID = "kap_bist_companies"
PARSER_VERSION = "1"
CSV_COLUMNS = ("code", "company_name", "province", "audit_company")

# BIST company codes are 3-6 upper-case ASCII letters/digits (e.g. THYAO, ASELS).
_CODE_RE = re.compile(r"^[A-Z0-9]{3,6}$")
_MAX_FIELD = 300

# Header labels accepted in the saved HTML table (English and Turkish page variants).
_RAW_HEADER_ALIASES = {
    "code": "code",
    "kod": "code",
    "kodu": "code",
    "company name": "company_name",
    "company": "company_name",
    "şirket ünvanı": "company_name",
    "şirket unvanı": "company_name",
    "unvan": "company_name",
    "province": "province",
    "şehir": "province",
    "il": "province",
    "independent audit company": "audit_company",
    "audit company": "audit_company",
    "bağımsız denetim kuruluşu": "audit_company",
    "denetim kuruluşu": "audit_company",
}
# Labels are compared Turkish-folded (İ/I/ı/i, Ş, Ü, Ğ ...), so "ŞİRKET ÜNVANI" and
# "Şirket Ünvanı" both match without relying on str.lower() (which mangles İ).
_HEADER_ALIASES = {fold_turkish(label): field for label, field in _RAW_HEADER_ALIASES.items()}


@dataclass(frozen=True)
class KapCompanyRecord:
    code: str
    company_name: str
    province: str | None
    audit_company: str | None


def _clean(value: str) -> str:
    return " ".join(value.split())


class _TableCollector(HTMLParser):
    """Collects every <table> as rows of cell text. ``script``/``style`` content is skipped,
    so nothing executable ever reaches the result."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._depth = 0
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "table":
            self._depth += 1
            if self._depth == 1:
                self.tables.append([])
        elif self._depth == 1 and tag == "tr":
            self._row = []
        elif self._depth == 1 and tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "table":
            self._depth = max(0, self._depth - 1)
        elif self._depth == 1 and tag in ("td", "th") and self._cell is not None:
            if self._row is not None:
                self._row.append(_clean("".join(self._cell)))
            self._cell = None
        elif self._depth == 1 and tag == "tr" and self._row is not None:
            if self.tables and any(self._row):
                self.tables[-1].append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None and not self._skip:
            self._cell.append(data)


def _decode(data: bytes) -> str:
    if not data or not data.strip():
        raise NotADataFileError("empty body")
    if b"\x00" in data[:4096]:
        raise NotADataFileError("binary content (NUL bytes)")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise NotADataFileError(f"not valid UTF-8: {exc.reason}") from exc


def _finish(rows: list[dict[str, str]]) -> ParseResult[KapCompanyRecord]:
    result: ParseResult[KapCompanyRecord] = ParseResult()
    seen: set[str] = set()
    for index, row in enumerate(rows, start=1):
        result.total_rows += 1
        code = row.get("code", "").strip()
        name = _clean(row.get("company_name", ""))
        try:
            if not _CODE_RE.match(code):
                raise ValueError(f"invalid symbol code {code!r}")
            if not name:
                raise ValueError("blank company name")
            if len(name) > _MAX_FIELD:
                raise ValueError("company name too long")
            if code in seen:
                raise ValueError(f"duplicate code {code!r}")
        except ValueError as exc:
            result.unparsable += 1
            result.warnings.append(ParseWarning("INVALID_ROW", f"row {index}: {exc}", index))
            continue
        seen.add(code)
        result.records.append(
            KapCompanyRecord(
                code=code,
                company_name=name,
                province=_clean(row.get("province", ""))[:_MAX_FIELD] or None,
                audit_company=_clean(row.get("audit_company", ""))[:_MAX_FIELD] or None,
            )
        )
    return result


def parse_kap_csv(data: bytes) -> ParseResult[KapCompanyRecord]:
    text = _decode(data)
    if text.lstrip().startswith("<"):
        raise NotADataFileError("body looks like HTML, not the normalized CSV")
    reader = csv.DictReader(io.StringIO(text))
    header = [(h or "").strip().lower() for h in (reader.fieldnames or [])]
    missing = [c for c in CSV_COLUMNS if c not in header]
    if missing:
        raise SchemaMismatchError(f"CSV is missing required columns: {missing}")
    rows = [{(k or "").strip().lower(): (v or "") for k, v in row.items()} for row in reader]
    return _finish(rows)


def parse_kap_html(data: bytes) -> ParseResult[KapCompanyRecord]:
    text = _decode(data)
    collector = _TableCollector()
    collector.feed(text)
    collector.close()
    for table in collector.tables:
        if not table:
            continue
        mapping = {
            position: _HEADER_ALIASES[fold_turkish(label)]
            for position, label in enumerate(table[0])
            if fold_turkish(label) in _HEADER_ALIASES
        }
        if {"code", "company_name"} <= set(mapping.values()):
            rows = [
                {mapping[i]: cell for i, cell in enumerate(row) if i in mapping}
                for row in table[1:]
            ]
            return _finish(rows)
    raise SchemaMismatchError("no table with Code and Company Name columns was found")


def parse_kap_snapshot(data: bytes) -> ParseResult[KapCompanyRecord]:
    """Auto-detects a saved HTML page vs the normalized CSV."""

    head = data[:2048].lstrip(b"\xef\xbb\xbf \r\n\t").lower()
    if head.startswith((b"<!doctype", b"<html", b"<table", b"<")):
        return parse_kap_html(data)
    return parse_kap_csv(data)
