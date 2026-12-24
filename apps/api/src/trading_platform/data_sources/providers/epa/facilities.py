"""Read EPA's ``PUB_DIM_FACILITY`` table, one reporting year at a time.

Read live on 2026-12-23 (``/efservice/PUB_DIM_FACILITY/YEAR/2021/JSON``). ``parent_company`` is free
text like ``NEXTERA ENERGY RESOURCES (50%); TERRA-GEN POWER LLC (50%)``. It is read strictly: what
does not fit is kept as it is and flagged, never repaired.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

PARSER_VERSION = "epa-facility-1"
#: the first reporting year of the programme
FIRST_YEAR = 2010
# greedy name: "MITSUBISHI CORP (AMERICAS) (100%)" has brackets in the name
_OWNER = re.compile(r"(?P<name>.*\S)\s*\(\s*(?P<share>\d{1,3}(?:\.\d+)?)?\s*%\s*\)", re.DOTALL)
_SHARE_TOLERANCE = Decimal("1")


class EpaFormatError(ValueError):
    """The answer is not the table this reader knows. Nothing of it is used."""


class OwnerNote(StrEnum):
    NONE_GIVEN = "NONE_GIVEN"  # EPA lists no parent company
    SHARE_UNREADABLE = "SHARE_UNREADABLE"  # at least one share is missing or not a percentage
    SHARES_NOT_100 = "SHARES_NOT_100"  # the listed shares do not add up to 100%


@dataclass(frozen=True)
class Owner:
    name: str
    share: Decimal | None


@dataclass(frozen=True)
class Facility:
    facility_id: int
    name: str
    city: str | None
    state: str | None
    latitude: float | None
    longitude: float | None
    naics_code: str | None
    parent_text: str | None
    owners: tuple[Owner, ...]
    owner_note: OwnerNote | None


def table_url(base: str, year: int) -> str:
    return f"{base}/PUB_DIM_FACILITY/YEAR/{year:d}/JSON"


def count_url(base: str, year: int) -> str:
    return f"{base}/PUB_DIM_FACILITY/YEAR/{year:d}/COUNT/JSON"


def parse_owners(text: str | None) -> tuple[tuple[Owner, ...], OwnerNote | None]:
    parts = [" ".join(part.split()) for part in (text or "").split(";")]
    parts = [part for part in parts if part]
    if not parts:
        return (), OwnerNote.NONE_GIVEN
    owners: list[Owner] = []
    readable = True
    for part in parts:
        match = _OWNER.fullmatch(part)
        if match is None:
            owners.append(Owner(part, None))
            readable = False
            continue
        share: Decimal | None = None
        if match["share"] is not None:
            try:
                share = Decimal(match["share"])
            except InvalidOperation:  # pragma: no cover - the pattern allows digits only
                share = None
        if share is None or share > 100:
            share, readable = None, False
        owners.append(Owner(match["name"], share))
    if not readable:
        return tuple(owners), OwnerNote.SHARE_UNREADABLE
    total = sum((owner.share for owner in owners if owner.share is not None), Decimal(0))
    off = abs(total - 100) > _SHARE_TOLERANCE
    return tuple(owners), OwnerNote.SHARES_NOT_100 if off else None


def _rows(content: bytes) -> list[dict[str, Any]]:
    try:
        rows = json.loads(content)
    except (ValueError, UnicodeDecodeError) as exc:
        raise EpaFormatError("EPA's answer is not readable JSON") from exc
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise EpaFormatError("EPA's answer is not a list of rows")
    return rows


def parse_count(content: bytes) -> int:
    rows = _rows(content)
    if len(rows) != 1 or not isinstance(rows[0].get("TOTALQUERYRESULTS"), int):
        raise EpaFormatError("EPA's row count is missing")
    return int(rows[0]["TOTALQUERYRESULTS"])


def _text(row: dict[str, Any], key: str) -> str | None:
    value = row.get(key)
    if value is None:
        return None
    return " ".join(str(value).replace("\x00", "").split()) or None


def _number(value: Any, limit: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if -limit <= value <= limit else None


def parse_facilities(content: bytes, year: int) -> list[Facility]:
    """Every row of one year. A row of another year or a repeated facility refuses the file."""

    out: list[Facility] = []
    seen: set[int] = set()
    for row in _rows(content):
        facility_id, name = row.get("facility_id"), _text(row, "facility_name")
        if not isinstance(facility_id, int) or row.get("year") != year or name is None:
            raise EpaFormatError("a row has no facility number, no name, or another year")
        if facility_id in seen:
            raise EpaFormatError(f"facility {facility_id} appears twice")
        seen.add(facility_id)
        latitude = _number(row.get("latitude"), 90)
        longitude = _number(row.get("longitude"), 180)
        if latitude is None or longitude is None or (latitude == 0 and longitude == 0):
            latitude = longitude = None
        naics = _text(row, "naics_code")
        owners, note = parse_owners(_text(row, "parent_company"))
        out.append(
            Facility(
                facility_id=facility_id,
                name=name,
                city=_text(row, "city"),
                state=_text(row, "state"),
                latitude=latitude,
                longitude=longitude,
                naics_code=naics if naics and naics.isdigit() else None,
                parent_text=_text(row, "parent_company"),
                owners=owners,
                owner_note=note,
            )
        )
    if not out:
        raise EpaFormatError(f"EPA has no facilities for {year}")
    return out
