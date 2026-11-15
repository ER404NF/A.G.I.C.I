"""Numeric filing comparison (M8.33, M8.34): what a number is in one filing against another.

Pure: it takes the normalized facts of two filings and says, per canonical metric and period, what
changed. It reads nothing and decides nothing about which filings to compare.

A number that moved is not the whole story (M8.34: "a number change without context can be
misleading"), so every compared pair also says whether the source concept changed, whether the unit
changed, whether the period length changed, and whether a tag crossed between the standard and a
custom taxonomy. A change in unit is reported as exactly that, with no arithmetic: dollars against
euros is not a delta.

Modes:

* ``FILING_VS_PREVIOUS_VERSION`` and ``AMENDMENT_DIFF`` compare the same period across two filings:
  what a later filing says about the periods an earlier one reported (a restatement or an
  amendment). Facts present in only one are ADDED or REMOVED.
* ``PERIOD_OVER_PERIOD`` and ``YEAR_OVER_YEAR`` compare each filing's own reporting period (its
  latest period) metric by metric, so a second-quarter filing is set against the first-quarter one,
  or against the second quarter a year before. The period length is part of the context: a quarter
  set against a year-to-date is flagged, not silently compared.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Context, Decimal, InvalidOperation
from enum import StrEnum

_CTX = Context(prec=28, rounding=ROUND_HALF_EVEN)
STANDARD_TAXONOMIES = frozenset({"us-gaap", "ifrs-full", "dei"})
_YEAR_DAYS = (350, 380)


class DiffMode(StrEnum):
    FILING_VS_PREVIOUS_VERSION = "FILING_VS_PREVIOUS_VERSION"
    AMENDMENT_DIFF = "AMENDMENT_DIFF"
    PERIOD_OVER_PERIOD = "PERIOD_OVER_PERIOD"
    YEAR_OVER_YEAR = "YEAR_OVER_YEAR"


SAME_PERIOD_MODES = frozenset({DiffMode.FILING_VS_PREVIOUS_VERSION, DiffMode.AMENDMENT_DIFF})


class Change(StrEnum):
    CHANGED = "CHANGED"
    UNCHANGED = "UNCHANGED"
    ADDED = "ADDED"  # only in the current filing
    REMOVED = "REMOVED"  # only in the previous filing


@dataclass(frozen=True)
class FactView:
    """One normalized fact as one filing carries it."""

    metric: str
    unit: str
    value: Decimal
    period_start: date | None
    period_end: date | None
    instant_date: date | None
    period_semantics: str
    origin: str  # REPORTED | DERIVED
    concept: str | None  # "taxonomy:concept"; None for a derived value
    normalized_fact_id: str

    @property
    def reference(self) -> date | None:
        return self.period_end or self.instant_date

    @property
    def taxonomy(self) -> str | None:
        return None if self.concept is None else self.concept.split(":", 1)[0]


@dataclass(frozen=True)
class DiffLine:
    metric: str
    change: Change
    current: FactView | None
    previous: FactView | None
    absolute_change: Decimal | None
    percent_change: Decimal | None
    unit_changed: bool
    concept_changed: bool
    custom_standard_changed: bool
    period_length_changed: bool
    flags: tuple[str, ...]


@dataclass(frozen=True)
class DiffResult:
    mode: DiffMode
    lines: tuple[DiffLine, ...]
    warnings: tuple[str, ...]

    def counts(self) -> dict[str, int]:
        out = dict.fromkeys((c.value for c in Change), 0)
        for line in self.lines:
            out[line.change.value] += 1
        return out


_PERCENT_PLACES = Decimal("0.000001")


def _percent(current: Decimal, previous: Decimal) -> Decimal | None:
    """The change as a percentage of the previous value, to six decimals with trailing zeros
    dropped, so the same change always prints the same way (-5, not -5.00 or -5.0000)."""

    if previous == 0:
        return None  # a change from zero has no percentage, and no number is invented for it
    raw = _CTX.multiply(_CTX.divide(current, previous) - 1, Decimal(100))
    try:
        return _CTX.quantize(raw, _PERCENT_PLACES).normalize(_CTX)
    except InvalidOperation:  # too large to round to six places within the context's precision
        return raw.normalize(_CTX)


def _pair(current: FactView, previous: FactView) -> DiffLine:
    unit_changed = current.unit != previous.unit
    absolute: Decimal | None = None
    percent: Decimal | None = None
    flags: list[str] = []
    if unit_changed:
        flags.append("UNIT_CHANGED_NO_COMPARISON")
    else:
        absolute = _CTX.subtract(current.value, previous.value)
        percent = _percent(current.value, previous.value)
        if previous.value == 0 and current.value != 0:
            flags.append("PREVIOUS_IS_ZERO")
    concept_changed = (
        current.concept is not None
        and previous.concept is not None
        and current.concept != previous.concept
    )
    custom_standard_changed = (
        current.taxonomy is not None
        and previous.taxonomy is not None
        and (current.taxonomy in STANDARD_TAXONOMIES) != (previous.taxonomy in STANDARD_TAXONOMIES)
    )
    if current.origin != previous.origin:
        flags.append("ORIGIN_CHANGED")  # a filed value against one derived here
    changed = unit_changed or current.value != previous.value
    return DiffLine(
        metric=current.metric,
        change=Change.CHANGED if changed else Change.UNCHANGED,
        current=current,
        previous=previous,
        absolute_change=absolute,
        percent_change=percent,
        unit_changed=unit_changed,
        concept_changed=concept_changed,
        custom_standard_changed=custom_standard_changed,
        period_length_changed=current.period_semantics != previous.period_semantics,
        flags=tuple(flags),
    )


def _alone(fact: FactView, *, in_current: bool) -> DiffLine:
    return DiffLine(
        metric=fact.metric,
        change=Change.ADDED if in_current else Change.REMOVED,
        current=fact if in_current else None,
        previous=None if in_current else fact,
        absolute_change=None,
        percent_change=None,
        unit_changed=False,
        concept_changed=False,
        custom_standard_changed=False,
        period_length_changed=False,
        flags=(),
    )


def _prefer_filed(facts: Sequence[FactView]) -> list[FactView]:
    """One fact per (unit, origin) group is expected; keep filed ahead of derived."""

    return sorted(facts, key=lambda f: (f.origin != "REPORTED", f.unit, f.normalized_fact_id))


def _match(current: Sequence[FactView], previous: Sequence[FactView]) -> list[DiffLine]:
    """Pair the facts of ONE metric and period: same unit first, then a lone leftover on each
    side as a unit change, then whatever remains as added or removed."""

    cur, prev = _prefer_filed(current), _prefer_filed(previous)
    lines: list[DiffLine] = []
    for fact in list(cur):
        # the closest counterpart first: the same unit, period length and origin, then looser. A
        # filing can carry a quarter and a year ending the same day; a quarter is paired with the
        # quarter, never with whichever happened to sort first.
        same = None
        for accept in (
            lambda p, f=fact: (
                p.unit == f.unit
                and p.period_semantics == f.period_semantics
                and p.origin == f.origin
            ),
            lambda p, f=fact: p.unit == f.unit and p.period_semantics == f.period_semantics,
            lambda p, f=fact: p.unit == f.unit and p.origin == f.origin,
            lambda p, f=fact: p.unit == f.unit,
        ):
            same = next((p for p in prev if accept(p)), None)
            if same is not None:
                break
        if same is not None:
            lines.append(_pair(fact, same))
            cur.remove(fact)
            prev.remove(same)
    if len(cur) == 1 and len(prev) == 1:
        lines.append(_pair(cur.pop(), prev.pop()))
    lines.extend(_alone(f, in_current=True) for f in cur)
    lines.extend(_alone(f, in_current=False) for f in prev)
    return lines


def _primary(facts: Sequence[FactView], report_period_end: date | None) -> list[FactView]:
    """A filing's own reporting period: the facts that end on its report date, or, when it has none,
    on the latest date any of its facts reaches."""

    target = report_period_end
    if target is None:
        dates = [f.reference for f in facts if f.reference is not None]
        target = max(dates) if dates else None
    if target is None:
        return []
    return [f for f in facts if f.reference == target]


def _subject(line: DiffLine) -> FactView:
    fact = line.current or line.previous
    if fact is None:
        raise ValueError("a diff line has neither a current nor a previous fact")
    return fact


def compare(
    mode: DiffMode,
    current: Sequence[FactView],
    previous: Sequence[FactView],
    *,
    current_report_end: date | None = None,
    previous_report_end: date | None = None,
) -> DiffResult:
    warnings: list[str] = []
    lines: list[DiffLine] = []

    if mode in SAME_PERIOD_MODES:
        by_key: dict[tuple[object, ...], tuple[list[FactView], list[FactView]]] = defaultdict(
            lambda: ([], [])
        )
        for fact in current:
            by_key[(fact.metric, fact.period_start, fact.period_end, fact.instant_date)][0].append(
                fact
            )
        for fact in previous:
            by_key[(fact.metric, fact.period_start, fact.period_end, fact.instant_date)][1].append(
                fact
            )
        for cur, prev in by_key.values():
            lines.extend(_match(cur, prev))
    else:
        cur_primary = _primary(current, current_report_end)
        prev_primary = _primary(previous, previous_report_end)
        cur_end = cur_primary[0].reference if cur_primary else None
        prev_end = prev_primary[0].reference if prev_primary else None
        if cur_end is not None and prev_end is not None:
            gap = (cur_end - prev_end).days
            if gap <= 0:
                warnings.append(
                    f"The 'previous' filing's period ends {prev_end}, which is not before the "
                    f"current one's ({cur_end}): the comparison runs backwards in time."
                )
            elif mode is DiffMode.YEAR_OVER_YEAR and not _YEAR_DAYS[0] <= gap <= _YEAR_DAYS[1]:
                warnings.append(
                    f"The two periods end {gap} days apart, not about a year: this is not a "
                    "year-over-year comparison."
                )
        elif not cur_primary or not prev_primary:
            warnings.append("One of the filings has no facts for its reporting period.")
        by_metric: dict[str, tuple[list[FactView], list[FactView]]] = defaultdict(lambda: ([], []))
        for fact in cur_primary:
            by_metric[fact.metric][0].append(fact)
        for fact in prev_primary:
            by_metric[fact.metric][1].append(fact)
        for cur, prev in by_metric.values():
            lines.extend(_match(cur, prev))

    if not lines:
        warnings.append("The two filings have no normalized facts to compare.")
    if any(line.unit_changed for line in lines):
        warnings.append("A metric changed unit between the filings; it is shown but not compared.")
    if any(line.concept_changed for line in lines):
        warnings.append("The source concept behind some metrics changed between the filings.")
    # by metric; within one, compared pairs ahead of what is only on one side, then by date
    ordered = sorted(
        lines,
        key=lambda ln: (
            ln.metric,
            ln.change in (Change.ADDED, Change.REMOVED),
            _subject(ln).reference or date.min,
            _subject(ln).unit,
        ),
    )
    return DiffResult(mode, tuple(ordered), tuple(warnings))
