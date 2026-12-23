"""Quarter values derived from year-to-date facts (M8.22).

A 10-Q reports three-month AND year-to-date durations; the filed values are never overwritten. When
a quarter-only value was not itself reported it can be derived, and only by subtraction of two
filed facts that start on the SAME fiscal-year start date:

    Q2 = six-month YTD  - Q1
    Q3 = nine-month YTD - six-month YTD
    Q4 = annual         - nine-month YTD

A derived value is marked DERIVED with the ids of both operands and the formula, so it can always be
traced back. Facts that are not additive are never derived: per-share values (weighted share counts
change between periods) and share counts. Only currency-denominated flow metrics qualify. A derived
quarter is never created where the quarter was reported directly, and a YTD fact with no base period
is reported as a MISSING_PRIOR_PERIOD gap rather than guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from trading_platform.fundamentals.normalization.periods import PeriodSemantics, classify_period
from trading_platform.fundamentals.normalization.units import UnitFamily, classify_unit

FORMULA = {
    PeriodSemantics.YTD_2Q: "YTD_2Q - Q1",
    PeriodSemantics.YTD_3Q: "YTD_3Q - YTD_2Q",
    PeriodSemantics.ANNUAL: "ANNUAL - YTD_3Q",
}
# the base period a YTD / annual fact is reduced by
_BASE = {
    PeriodSemantics.YTD_2Q: PeriodSemantics.QUARTER_ONLY,
    PeriodSemantics.YTD_3Q: PeriodSemantics.YTD_2Q,
    PeriodSemantics.ANNUAL: PeriodSemantics.YTD_3Q,
}
_DERIVABLE = frozenset({PeriodSemantics.QUARTER_ONLY, *_BASE.keys(), *_BASE.values()})


@dataclass(frozen=True)
class FlowFact:
    """A reported duration fact, as selected for one point in time by the caller."""

    metric: str
    unit: str
    period_start: date
    period_end: date
    semantics: PeriodSemantics
    value: Decimal
    source_fact_id: str
    accession: str
    knowledge_start: datetime
    consolidation_scope: str | None = None  # M8.47; SEC company facts state none


@dataclass(frozen=True)
class DerivedQuarter:
    metric: str
    unit: str
    period_start: date
    period_end: date
    value: Decimal
    formula: str
    minuend: FlowFact  # the longer period
    subtrahend: FlowFact  # the base period
    knowledge_start: datetime  # knowable only once BOTH operands were


@dataclass(frozen=True)
class MissingPrior:
    metric: str
    unit: str
    period_end: date
    semantics: PeriodSemantics
    needed: PeriodSemantics
    flag: str = "MISSING_PRIOR_PERIOD"


@dataclass(frozen=True)
class DerivationResult:
    derived: tuple[DerivedQuarter, ...]
    missing: tuple[MissingPrior, ...]


def _additive(fact: FlowFact) -> bool:
    return classify_unit(fact.unit).family is UnitFamily.CURRENCY


def derive_quarters(facts: list[FlowFact]) -> DerivationResult:
    flows = [f for f in facts if f.semantics in _DERIVABLE and _additive(f)]
    by_key: dict[tuple[str, str, date, PeriodSemantics], FlowFact] = {}
    for fact in sorted(flows, key=lambda f: (f.knowledge_start, f.source_fact_id)):
        # the earliest-known fact for a key is the one derived from; callers pass one version
        by_key.setdefault((fact.metric, fact.unit, fact.period_start, fact.semantics), fact)

    reported_quarters = {
        (f.metric, f.unit, f.period_start, f.period_end)
        for f in flows
        if f.semantics is PeriodSemantics.QUARTER_ONLY
    }
    derived: list[DerivedQuarter] = []
    missing: list[MissingPrior] = []
    for longer in sorted(by_key.values(), key=lambda f: (f.metric, f.period_start, f.period_end)):
        if longer.semantics not in _BASE:
            continue
        base = by_key.get(
            (longer.metric, longer.unit, longer.period_start, _BASE[longer.semantics])
        )
        if base is None or base.period_end >= longer.period_end:
            missing.append(
                MissingPrior(
                    longer.metric,
                    longer.unit,
                    longer.period_end,
                    longer.semantics,
                    _BASE[longer.semantics],
                )
            )
            continue
        if base.consolidation_scope != longer.consolidation_scope:
            # M8.47: a consolidated figure is never reduced by an unconsolidated one
            missing.append(
                MissingPrior(
                    longer.metric,
                    longer.unit,
                    longer.period_end,
                    longer.semantics,
                    _BASE[longer.semantics],
                    flag="CONSOLIDATION_MISMATCH",
                )
            )
            continue
        quarter_start = base.period_end + timedelta(days=1)
        if (
            classify_period(quarter_start, longer.period_end, None).semantics
            is not PeriodSemantics.QUARTER_ONLY
        ):
            missing.append(
                MissingPrior(
                    longer.metric,
                    longer.unit,
                    longer.period_end,
                    longer.semantics,
                    _BASE[longer.semantics],
                    flag="UNUSUAL_DURATION",
                )
            )
            continue
        if (longer.metric, longer.unit, quarter_start, longer.period_end) in reported_quarters:
            continue  # the quarter was reported directly: never replace a filed value
        derived.append(
            DerivedQuarter(
                metric=longer.metric,
                unit=longer.unit,
                period_start=quarter_start,
                period_end=longer.period_end,
                value=longer.value - base.value,
                formula=FORMULA[longer.semantics],
                minuend=longer,
                subtrahend=base,
                knowledge_start=max(longer.knowledge_start, base.knowledge_start),
            )
        )
    return DerivationResult(tuple(derived), tuple(missing))
