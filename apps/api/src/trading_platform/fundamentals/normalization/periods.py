"""Period semantics (M8.20-M8.22).

A duration is classified from its OWN start and end, in inclusive days, never from the fiscal-period
label of the filing that carried it: a 10-Q for Q2 legitimately contains a three-month fact, a
six-month year-to-date fact and prior-year comparatives, and the filing's ``fp`` is the same on all
of them. Fiscal calendars are not assumed to be calendar quarters: the day ranges cover 13-week
(52/53-week) and calendar-month years alike, and anything outside them is UNCLASSIFIED rather than
rounded to the nearest label.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum


class PeriodSemantics(StrEnum):
    INSTANT = "INSTANT"
    QUARTER_ONLY = "QUARTER_ONLY"  # about three months
    YTD_2Q = "YTD_2Q"  # about six months, from the fiscal year start
    YTD_3Q = "YTD_3Q"  # about nine months, from the fiscal year start
    ANNUAL = "ANNUAL"  # about a year
    UNCLASSIFIED = "UNCLASSIFIED"


# Inclusive-day ranges. 84-98 is 12-14 weeks, 168-196 is 24-28, 252-294 is 36-42, 350-378 is
# 50-54 weeks; calendar quarters (90-92), halves (181-184), nine months (273-276) and years
# (365-366) all fall inside.
_RANGES: tuple[tuple[PeriodSemantics, int, int], ...] = (
    (PeriodSemantics.QUARTER_ONLY, 84, 98),
    (PeriodSemantics.YTD_2Q, 168, 196),
    (PeriodSemantics.YTD_3Q, 252, 294),
    (PeriodSemantics.ANNUAL, 350, 378),
)

# What a filing's fiscal period label allows, used only as a cross-check.
_EXPECTED_BY_FP: dict[str, frozenset[PeriodSemantics]] = {
    "Q1": frozenset({PeriodSemantics.QUARTER_ONLY}),
    "Q2": frozenset({PeriodSemantics.QUARTER_ONLY, PeriodSemantics.YTD_2Q}),
    "Q3": frozenset({PeriodSemantics.QUARTER_ONLY, PeriodSemantics.YTD_3Q}),
    "FY": frozenset({PeriodSemantics.ANNUAL, PeriodSemantics.QUARTER_ONLY}),
}


def duration_days(start: date, end: date) -> int:
    """Inclusive: 2026-01-01 to 2026-03-31 is 90 days."""

    if end < start:
        raise ValueError("a period cannot end before it starts")
    return (end - start).days + 1


@dataclass(frozen=True)
class PeriodClassification:
    semantics: PeriodSemantics
    days: int | None
    unusual_duration: bool  # UNUSUAL_DURATION quality flag
    fp_consistent: bool | None  # None when there is no fiscal-period label to check


def classify_period(
    start: date | None, end: date | None, instant: date | None, fiscal_period: str | None = None
) -> PeriodClassification:
    if instant is not None:
        return PeriodClassification(PeriodSemantics.INSTANT, None, False, None)
    if start is None or end is None:
        return PeriodClassification(PeriodSemantics.UNCLASSIFIED, None, True, None)
    days = duration_days(start, end)
    for semantics, low, high in _RANGES:
        if low <= days <= high:
            expected = _EXPECTED_BY_FP.get(fiscal_period) if fiscal_period else None
            return PeriodClassification(
                semantics, days, False, None if expected is None else semantics in expected
            )
    return PeriodClassification(PeriodSemantics.UNCLASSIFIED, days, True, None)


def contiguous(earlier_end: date, later_start: date) -> bool:
    """The later period starts the day after the earlier one ends."""

    return later_start == earlier_end + timedelta(days=1)
