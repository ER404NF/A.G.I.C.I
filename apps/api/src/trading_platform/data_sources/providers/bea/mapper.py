"""Map BEA NIPA rows to the canonical ``MacroObservation`` (M0.6.6).

M0.12 defines no schema of its own for BEA, so the macro contract is reused (spec/CONTRACTS.md
contract rule), as the ECB and BLS adapters do. Conventions, all stated rather than guessed:

* ``series_id`` is ``BEA_NIPA_<SeriesCode>_<A|Q|M>``; the frequency is part of the id because the
  same NIPA series is published annually, quarterly and monthly and the periods must not collide.
* ``observation_date`` is the first day of the period (the FRED convention): ``2025`` -> 2025-01-01,
  ``2025Q3`` -> 2025-07-01, ``2025M09`` -> 2025-09-01.
* ``value`` is the number BEA reported (commas removed), NOT multiplied by ``UNIT_MULT``; the
  multiplier is written into the unit text (``Billions of dollars`` already says it for BEA's own
  CL_UNIT; ``x10^n`` is appended when ``UNIT_MULT`` is not 0). A value BEA marks as unavailable
  (``(NA)``, ``(D)``, ``...`` or empty) becomes ``None``: missing is kept explicit (M0.36).
* BEA revises its estimates and an API call returns only the latest vintage, so ``vintage_start``
  is the day the value was retrieved (``retrieved_at``, never defaulted) and the vintage is open.
"""

from __future__ import annotations

import re
from datetime import date

from trading_platform.data_sources.contracts import MacroObservation
from trading_platform.data_sources.providers.bea.models import BeaNipaRow

_OPEN_ENDED_VINTAGE = date(9999, 12, 31)
_ANNUAL = re.compile(r"^(\d{4})$")
_QUARTERLY = re.compile(r"^(\d{4})Q([1-4])$")
_MONTHLY = re.compile(r"^(\d{4})M(0?[1-9]|1[0-2])$")
#: What BEA prints instead of a number. Anything else that is not a number raises.
_MISSING = frozenset({"", "(NA)", "(D)", "(NM)", "(S)", "...", "n.a.", "NA"})


def period_start(time_period: str) -> tuple[date, str]:
    """The first day of a NIPA ``TimePeriod`` and its frequency letter (A, Q or M)."""

    if match := _ANNUAL.match(time_period):
        return date(int(match.group(1)), 1, 1), "A"
    if match := _QUARTERLY.match(time_period):
        return date(int(match.group(1)), (int(match.group(2)) - 1) * 3 + 1, 1), "Q"
    if match := _MONTHLY.match(time_period):
        return date(int(match.group(1)), int(match.group(2)), 1), "M"
    raise ValueError(f"unsupported BEA TimePeriod: {time_period!r}")


def parse_value(data_value: str) -> float | None:
    text = data_value.strip()
    if text in _MISSING:
        return None
    return float(text.replace(",", ""))


def unit_text(row: BeaNipaRow) -> str:
    unit = row.CL_UNIT.strip() or row.metric_name.strip()
    multiplier = row.UNIT_MULT.strip()
    if multiplier and multiplier != "0":
        unit = f"{unit} x10^{int(multiplier)}"
    return unit


def map_nipa_row(row: BeaNipaRow, *, retrieved_at: date) -> MacroObservation:
    observed, frequency = period_start(row.TimePeriod)
    return MacroObservation(
        series_id=f"BEA_NIPA_{row.SeriesCode}_{frequency}",
        observation_date=observed,
        value=parse_value(row.DataValue),
        unit=unit_text(row),
        vintage_start=retrieved_at,
        vintage_end=_OPEN_ENDED_VINTAGE,
        source="bea",
    )
