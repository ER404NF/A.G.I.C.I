"""ISO 10383 Market Identifier Code registry parser (M3.2.1, M3.13).

The registry is a CSV. The columns this parser needs (header matched case-insensitively, extra
columns ignored, order irrelevant)::

    MIC, OPERATING MIC, OPRT/SGMT, MARKET NAME-INSTITUTION DESCRIPTION,
    ISO COUNTRY CODE (ISO 3166), STATUS

Optional: LEGAL ENTITY NAME, LEI, MARKET CATEGORY CODE, ACRONYM, CITY, WEBSITE.

A missing required column is a schema mismatch (an anomaly-gate trigger), never a guess.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass

from trading_platform.instruments.parsers.common import (
    ParseResult,
    ParseWarning,
    SchemaMismatchError,
    decode_text,
)

ISO_MIC_PARSER_ID = "iso_mic"
PARSER_VERSION = "1"

REQUIRED_COLUMNS = (
    "MIC",
    "OPERATING MIC",
    "OPRT/SGMT",
    "MARKET NAME-INSTITUTION DESCRIPTION",
    "ISO COUNTRY CODE (ISO 3166)",
    "STATUS",
)
_OPTIONAL = {
    "LEGAL ENTITY NAME": "legal_entity_name",
    "LEI": "lei",
    "MARKET CATEGORY CODE": "market_category",
    "ACRONYM": "acronym",
    "CITY": "city",
    "WEBSITE": "website",
}
_MIC_RE = re.compile(r"^[A-Z0-9]{4}$")
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
_KNOWN_STATUS = {"ACTIVE", "UPDATED", "EXPIRED"}


@dataclass(frozen=True)
class IsoMicRecord:
    mic: str
    operating_mic: str
    mic_type: str  # OPRT (operating) | SGMT (segment)
    name: str
    country_code: str | None
    status: str
    legal_entity_name: str | None = None
    lei: str | None = None
    market_category: str | None = None
    acronym: str | None = None
    city: str | None = None
    website: str | None = None


def parse_iso_mic(data: bytes) -> ParseResult[IsoMicRecord]:
    text = decode_text(data)
    reader = csv.reader(io.StringIO(text))
    try:
        header = [cell.strip().upper() for cell in next(reader)]
    except StopIteration as exc:  # decode_text already rejects empty bodies
        raise SchemaMismatchError("no header row") from exc
    missing = [name for name in REQUIRED_COLUMNS if name not in header]
    if missing:
        raise SchemaMismatchError(f"ISO MIC header is missing columns: {', '.join(missing)}")
    index = {name: position for position, name in enumerate(header)}

    def cell(row: list[str], name: str) -> str | None:
        position = index.get(name)
        if position is None or position >= len(row):
            return None
        return row[position].strip() or None

    result: ParseResult[IsoMicRecord] = ParseResult()
    seen: set[str] = set()
    for line, row in enumerate(reader, start=2):
        if not any(part.strip() for part in row):
            continue
        result.total_rows += 1
        try:
            mic = (cell(row, "MIC") or "").upper()
            if not _MIC_RE.match(mic):
                raise ValueError(f"invalid MIC {mic!r}")
            if mic in seen:
                raise ValueError(f"duplicate MIC {mic}")
            operating = (cell(row, "OPERATING MIC") or "").upper()
            if not _MIC_RE.match(operating):
                raise ValueError(f"{mic}: invalid operating MIC {operating!r}")
            kind = (cell(row, "OPRT/SGMT") or "").upper()
            if kind not in {"OPRT", "SGMT"}:
                raise ValueError(f"{mic}: OPRT/SGMT must be OPRT or SGMT, got {kind!r}")
            name = cell(row, "MARKET NAME-INSTITUTION DESCRIPTION")
            if not name:
                raise ValueError(f"{mic}: blank market name")
            country = (cell(row, "ISO COUNTRY CODE (ISO 3166)") or "").upper() or None
            if country is not None and not _COUNTRY_RE.match(country):
                raise ValueError(f"{mic}: invalid country code {country!r}")
            status = (cell(row, "STATUS") or "").upper()
            if status not in _KNOWN_STATUS:
                raise ValueError(f"{mic}: unknown status {status!r}")
            extras = {attr: cell(row, column) for column, attr in _OPTIONAL.items()}
            seen.add(mic)
            result.records.append(
                IsoMicRecord(
                    mic=mic,
                    operating_mic=operating,
                    mic_type=kind,
                    name=name,
                    country_code=country,
                    status=status,
                    **extras,
                )
            )
        except ValueError as exc:
            result.unparsable += 1
            result.warnings.append(ParseWarning("INVALID_ROW", f"line {line}: {exc}", line))
    return result
