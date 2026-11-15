"""Watchlist import/export formats (M3.12.9) — pure, no database.

* JSON export carries the local UUID AND human-recoverable identity fields, so a list
  can be re-imported into a different database (where UUIDs do not exist).
* CSV export is spreadsheet-safe: any user-controlled cell that could be read as a
  formula (starts with ``=``, ``+``, ``-``, ``@``, tab or CR) is prefixed with a single
  quote (OWASP CSV-injection guidance).
* Parsing is defensive: size/row caps, strict schema, and no field is trusted as
  authoritative identity here — resolution happens in ``import_service``.
"""

from __future__ import annotations

import csv
import io
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

SCHEMA_VERSION = 1
MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_IMPORT_ITEMS = 20_000
MAX_IMPORT_LISTS = 1_000

CSV_COLUMNS = [
    "watchlist_name",
    "position",
    "instrument_id",
    "symbol",
    "name",
    "market_mic",
    "instrument_type",
    "cusip",
    "sec_cik",
    "provider_hint",
    "note",
]

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


class ImportFormatError(ValueError):
    """The upload is not a valid watchlist export (mapped to a 422)."""


def csv_safe(value: object) -> str:
    text = "" if value is None else str(value)
    if text.startswith(_FORMULA_PREFIXES):
        return "'" + text
    return text


def unescape_csv_cell(value: str) -> str:
    """Inverse of ``csv_safe`` for our own exports: a leading quote guarding a formula
    character is removed so a round trip restores the original value."""

    if len(value) > 1 and value[0] == "'" and value[1] in "=+-@\t\r":
        return value[1:]
    return value


@dataclass(frozen=True)
class ImportedItem:
    instrument_id: uuid.UUID | None = None
    symbol: str | None = None
    name: str | None = None  # informational only; never used to match
    market_mic: str | None = None
    instrument_type: str | None = None
    cusip: str | None = None
    sec_cik: str | None = None
    provider_hint: str | None = None  # "<provider_id>:<provider_symbol>"
    note: str | None = None
    row: int = 0


@dataclass
class ImportedList:
    name: str
    items: list[ImportedItem] = field(default_factory=list)


# -- export ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ExportItem:
    position: int
    instrument_id: uuid.UUID
    symbol: str
    name: str
    market_mic: str | None
    instrument_type: str
    cusip: str | None
    sec_cik: str | None
    note: str | None


@dataclass(frozen=True)
class ExportList:
    name: str
    items: tuple[ExportItem, ...]


def export_json(lists: list[ExportList], exported_at: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "exported_at": exported_at,
        "watchlists": [
            {
                "name": wl.name,
                "items": [
                    {
                        "instrument_id": str(item.instrument_id),
                        "symbol": item.symbol,
                        "name": item.name,
                        "market_mic": item.market_mic,
                        "instrument_type": item.instrument_type,
                        "external_identifiers": {
                            key: value
                            for key, value in (("cusip", item.cusip), ("sec_cik", item.sec_cik))
                            if value
                        },
                        "note": item.note,
                    }
                    for item in wl.items
                ],
            }
            for wl in lists
        ],
    }


def export_csv(lists: list[ExportList]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for wl in lists:
        for item in wl.items:
            writer.writerow(
                [
                    csv_safe(wl.name),
                    item.position,
                    item.instrument_id,
                    csv_safe(item.symbol),
                    csv_safe(item.name),
                    csv_safe(item.market_mic),
                    csv_safe(item.instrument_type),
                    csv_safe(item.cusip),
                    csv_safe(item.sec_cik),
                    "",  # provider_hint is import-only; we never export provider identity
                    csv_safe(item.note),
                ]
            )
    return buffer.getvalue()


# -- import parsing ---------------------------------------------------------------------
def _opt_str(value: object, limit: int = 500) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ImportFormatError("expected a string value")
    text = value.strip()
    if len(text) > limit:
        raise ImportFormatError("a value is too long")
    return text or None


def _uuid_or_none(value: object) -> uuid.UUID | None:
    text = _opt_str(value, 64)
    if text is None:
        return None
    try:
        return uuid.UUID(text)
    except ValueError as exc:
        raise ImportFormatError(f"invalid instrument_id: {text!r}") from exc


def _check_size(raw: bytes) -> str:
    if len(raw) > MAX_IMPORT_BYTES:
        raise ImportFormatError("the upload is too large")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ImportFormatError("the upload is not valid UTF-8") from exc


def parse_json_import(raw: bytes) -> list[ImportedList]:
    try:
        document = json.loads(_check_size(raw))
    except json.JSONDecodeError as exc:
        raise ImportFormatError("the upload is not valid JSON") from exc
    if not isinstance(document, dict) or document.get("schema_version") != SCHEMA_VERSION:
        raise ImportFormatError(f"unsupported schema_version (expected {SCHEMA_VERSION})")
    lists = document.get("watchlists")
    if not isinstance(lists, list) or len(lists) > MAX_IMPORT_LISTS:
        raise ImportFormatError("'watchlists' must be a list")

    parsed: list[ImportedList] = []
    total = 0
    for entry in lists:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise ImportFormatError("every watchlist needs a string 'name'")
        items = entry.get("items", [])
        if not isinstance(items, list):
            raise ImportFormatError("'items' must be a list")
        current = ImportedList(name=entry["name"])
        for index, raw_item in enumerate(items, start=1):
            if not isinstance(raw_item, dict):
                raise ImportFormatError("every item must be an object")
            ids = raw_item.get("external_identifiers") or {}
            if not isinstance(ids, dict):
                raise ImportFormatError("'external_identifiers' must be an object")
            current.items.append(
                ImportedItem(
                    instrument_id=_uuid_or_none(raw_item.get("instrument_id")),
                    symbol=_opt_str(raw_item.get("symbol"), 64),
                    name=_opt_str(raw_item.get("name")),
                    market_mic=_opt_str(raw_item.get("market_mic"), 8),
                    instrument_type=_opt_str(raw_item.get("instrument_type"), 64),
                    cusip=_opt_str(ids.get("cusip"), 16),
                    sec_cik=_opt_str(ids.get("sec_cik"), 16),
                    provider_hint=_opt_str(raw_item.get("provider_hint"), 200),
                    note=_opt_str(raw_item.get("note"), 2000),
                    row=index,
                )
            )
            total += 1
            if total > MAX_IMPORT_ITEMS:
                raise ImportFormatError("too many items in one import")
        parsed.append(current)
    return parsed


def parse_csv_import(raw: bytes) -> list[ImportedList]:
    reader = csv.DictReader(io.StringIO(_check_size(raw)))
    if reader.fieldnames is None or "watchlist_name" not in reader.fieldnames:
        raise ImportFormatError("CSV must have a 'watchlist_name' column")
    unknown = set(reader.fieldnames) - set(CSV_COLUMNS)
    if unknown:
        raise ImportFormatError(f"unknown CSV columns: {sorted(unknown)}")

    grouped: dict[str, ImportedList] = {}
    total = 0
    for index, row in enumerate(reader, start=2):
        total += 1
        if total > MAX_IMPORT_ITEMS:
            raise ImportFormatError("too many items in one import")
        name = unescape_csv_cell((row.get("watchlist_name") or "").strip())
        if not name:
            raise ImportFormatError(f"row {index}: watchlist_name is required")

        def cell(key: str, limit: int = 500, _row: dict[str, str] = row) -> str | None:
            value = unescape_csv_cell((_row.get(key) or "").strip())
            if len(value) > limit:
                raise ImportFormatError("a value is too long")
            return value or None

        current = grouped.setdefault(name, ImportedList(name=name))
        current.items.append(
            ImportedItem(
                instrument_id=_uuid_or_none(cell("instrument_id", 64)),
                symbol=cell("symbol", 64),
                name=cell("name"),
                market_mic=cell("market_mic", 8),
                instrument_type=cell("instrument_type", 64),
                cusip=cell("cusip", 16),
                sec_cik=cell("sec_cik", 16),
                provider_hint=cell("provider_hint", 200),
                note=cell("note", 2000),
                row=index,
            )
        )
    if len(grouped) > MAX_IMPORT_LISTS:
        raise ImportFormatError("too many watchlists in one import")
    return list(grouped.values())
