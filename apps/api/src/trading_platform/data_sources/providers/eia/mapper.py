"""
Map EIA rows to the canonical ``MacroObservation`` (M0.6.6).

M0.13 defines no schema for EIA, so the macro contract is reused (spec/CONTRACTS.md contract rule).
EIA's tree has millions of series and each dataset names its own facets and columns, so the caller
decides what one series is and passes its ``series_id`` and ``unit`` (the unit comes from the
route's own metadata, ``data.<column>.units``); this module only reads ``period`` and one value
column.

* ``observation_date`` is the first day of the period: ``YYYY`` -> Jan 1, ``YYYY-MM`` -> the 1st,
  ``YYYY-Qn`` -> the first day of the quarter, ``YYYY-MM-DD`` as is. An hourly or other format
  raises instead of being guessed.
* A value that is absent, ``null``, empty or ``NA`` becomes ``None`` (missing stays explicit,
  M0.36); any other non-number raises.
* EIA revises its numbers and an API call returns the latest, so ``vintage_start`` is the retrieval
  day (``retrieved_at``, never defaulted) and the vintage is open.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

from trading_platform.data_sources.contracts import MacroObservation

_OPEN_ENDED_VINTAGE = date(9999, 12, 31)
_YEAR = re.compile(r"^(\d{4})$")
_MONTH = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
_QUARTER = re.compile(r"^(\d{4})-Q([1-4])$")
_DAY = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_MISSING = frozenset({"", "NA", "N/A", "-", "--", "W", "withheld"})


def period_start(period: str) -> date:
    text = period.strip()
    if match := _YEAR.match(text):
        return date(int(match.group(1)), 1, 1)
    if match := _MONTH.match(text):
        return date(int(match.group(1)), int(match.group(2)), 1)
    if match := _QUARTER.match(text):
        return date(int(match.group(1)), (int(match.group(2)) - 1) * 3 + 1, 1)
    if match := _DAY.match(text):
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    raise ValueError(f"unsupported EIA period: {period!r}")


def parse_value(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("an EIA value cannot be a boolean")
    if isinstance(value, int | float):
        return float(value)
    text = str(value).strip()
    if text in _MISSING:
        return None
    return float(text.replace(",", ""))


def map_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    series_id: str,
    value_column: str,
    unit: str,
    retrieved_at: date,
) -> list[MacroObservation]:
    observations = []
    for row in rows:
        if "period" not in row:
            raise ValueError("an EIA row has no period")
        if value_column not in row:
            raise ValueError(f"an EIA row has no {value_column!r} column")
        observations.append(
            MacroObservation(
                series_id=series_id,
                observation_date=period_start(str(row["period"])),
                value=parse_value(row[value_column]),
                unit=unit,
                vintage_start=retrieved_at,
                vintage_end=_OPEN_ENDED_VINTAGE,
                source="eia",
            )
        )
    return observations
