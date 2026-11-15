"""Derived fundamentals and TTM (M8.37, M8.38; rules decided in ADR-0020).

Pure functions over normalized facts that the CALLER has already selected for one point in time
(``pointintime.select_version``). Nothing here reads the database or the clock: ``calculated_at``
is passed in.

Every result is a ``DerivedValue``: either COMPUTED with ``formula``, ``formula_version``,
``input_fact_ids`` and the time it became knowable (the LATEST of its inputs' knowledge starts, so
a point-in-time read cannot see it early), or UNAVAILABLE with a machine-readable reason. A missing
or unusable input never becomes zero, a zero denominator never becomes a ratio, and a derived value
is never "reported by the company".

Sign convention (ADR-0020): canonical values are economic and signed, so capital expenditure is
NEGATIVE and free cash flow is ``operating_cash_flow + capital_expenditures``. Results that have a
REPORTED counterpart in the metric dictionary carry the dictionary's ``_derived`` name
(``free_cash_flow_derived``, ``gross_profit_derived``) so they can never pass for filed values.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, Context, Decimal
from enum import StrEnum

from trading_platform.fundamentals.domain.facts import PeriodType
from trading_platform.fundamentals.normalization.mappings import METRICS
from trading_platform.fundamentals.normalization.periods import PeriodSemantics
from trading_platform.fundamentals.normalization.units import UnitFamily, classify_unit

FORMULA_VERSION = "derived-v1"
_DIV = Context(
    prec=28, rounding=ROUND_HALF_EVEN
)  # a fixed context: results never depend on globals

# ADR-0020 definitions
_YOY_DAYS = (350, 380)  # between the period ends of the two compared periods
_TTM_SPAN_DAYS = (357, 378)  # first quarter start to last quarter end, inclusive
_MAX_QUARTER_GAP_DAYS = 7  # start of one quarter after the end of the previous one
_COMPARABLE = frozenset(
    {
        PeriodSemantics.QUARTER_ONLY,
        PeriodSemantics.YTD_2Q,
        PeriodSemantics.YTD_3Q,
        PeriodSemantics.ANNUAL,
    }
)


class DerivedStatus(StrEnum):
    COMPUTED = "COMPUTED"
    UNAVAILABLE = "UNAVAILABLE"


class Reason(StrEnum):
    MISSING_INPUT = "MISSING_INPUT"
    UNIT_MISMATCH = "UNIT_MISMATCH"
    PERIOD_MISMATCH = "PERIOD_MISMATCH"
    NON_POSITIVE_DENOMINATOR = "NON_POSITIVE_DENOMINATOR"
    NON_POSITIVE_BASE = "NON_POSITIVE_BASE"
    NOT_ADDITIVE = "NOT_ADDITIVE"
    MISSING_QUARTER = "MISSING_QUARTER"
    INCOMPATIBLE_PERIODS = "INCOMPATIBLE_PERIODS"
    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
    CONSOLIDATION_MISMATCH = "CONSOLIDATION_MISMATCH"
    FISCAL_CALENDAR_TRANSITION = "FISCAL_CALENDAR_TRANSITION"


@dataclass(frozen=True)
class MetricInput:
    """A normalized fact as seen at one point in time."""

    metric: str
    unit: str
    value: Decimal
    period_start: date | None
    period_end: date | None
    instant_date: date | None
    semantics: PeriodSemantics
    fact_id: str
    knowledge_start: datetime
    value_origin: str = "REPORTED"  # REPORTED | DERIVED
    # None = not stated (SEC companyfacts are consolidated-only; KAP will state it)
    consolidation_scope: str | None = None


@dataclass(frozen=True)
class DerivedValue:
    metric: str
    status: DerivedStatus
    value: Decimal | None
    unit: str | None
    reason: Reason | None
    formula: str
    formula_version: str
    input_fact_ids: tuple[str, ...]
    calculated_at: datetime
    knowledge_start: datetime | None
    period_start: date | None = None
    period_end: date | None = None
    instant_date: date | None = None
    flags: tuple[str, ...] = ()


def _check_clock(calculated_at: datetime) -> None:
    if calculated_at.tzinfo is None:
        raise ValueError("calculated_at must be timezone-aware")


def _present(inputs: Sequence[MetricInput | None]) -> list[MetricInput]:
    return [i for i in inputs if i is not None]


def _latest_knowledge(inputs: Sequence[MetricInput]) -> datetime | None:
    return max((i.knowledge_start for i in inputs), default=None)


def _unavailable(
    metric: str,
    formula: str,
    reason: Reason,
    inputs: Sequence[MetricInput | None],
    calculated_at: datetime,
) -> DerivedValue:
    present = _present(inputs)
    return DerivedValue(
        metric=metric,
        status=DerivedStatus.UNAVAILABLE,
        value=None,
        unit=None,
        reason=reason,
        formula=formula,
        formula_version=FORMULA_VERSION,
        input_fact_ids=tuple(i.fact_id for i in present),
        calculated_at=calculated_at,
        knowledge_start=_latest_knowledge(present),
    )


def _computed(
    metric: str,
    formula: str,
    value: Decimal,
    unit: str,
    inputs: Sequence[MetricInput],
    calculated_at: datetime,
    *,
    like: MetricInput | None = None,
    period: tuple[date, date] | None = None,
    flags: tuple[str, ...] = (),
) -> DerivedValue:
    """``like`` copies the period (or instant) of one input; ``period`` states it explicitly."""

    start = like.period_start if like is not None else (period[0] if period else None)
    end = like.period_end if like is not None else (period[1] if period else None)
    return DerivedValue(
        metric=metric,
        status=DerivedStatus.COMPUTED,
        value=value,
        unit=unit,
        reason=None,
        formula=formula,
        formula_version=FORMULA_VERSION,
        input_fact_ids=tuple(i.fact_id for i in inputs),
        calculated_at=calculated_at,
        knowledge_start=_latest_knowledge(inputs),
        period_start=start,
        period_end=end,
        instant_date=like.instant_date if like is not None else None,
        flags=flags,
    )


def _expect(fact: MetricInput | None, metric: str) -> None:
    if fact is not None and fact.metric != metric:
        raise ValueError(f"expected a {metric!r} fact, got {fact.metric!r}")


def _same_currency(a: MetricInput, b: MetricInput) -> bool:
    return (
        a.unit == b.unit
        and classify_unit(a.unit).family is UnitFamily.CURRENCY
        and classify_unit(b.unit).family is UnitFamily.CURRENCY
    )


def _same_duration(a: MetricInput, b: MetricInput) -> bool:
    return (
        a.period_start is not None
        and a.period_start == b.period_start
        and a.period_end is not None
        and a.period_end == b.period_end
        and a.semantics is b.semantics
    )


def _same_instant(a: MetricInput, b: MetricInput) -> bool:
    return a.instant_date is not None and a.instant_date == b.instant_date


def _pair(
    metric: str,
    formula: str,
    left_name: str,
    left: MetricInput | None,
    right_name: str,
    right: MetricInput | None,
    calculated_at: datetime,
    *,
    instant: bool,
) -> tuple[MetricInput, MetricInput] | DerivedValue:
    """Validate the two inputs of a binary formula; a ``DerivedValue`` means "unavailable"."""

    _check_clock(calculated_at)
    _expect(left, left_name)
    _expect(right, right_name)
    if left is None or right is None:
        return _unavailable(metric, formula, Reason.MISSING_INPUT, (left, right), calculated_at)
    if not _same_currency(left, right):
        return _unavailable(metric, formula, Reason.UNIT_MISMATCH, (left, right), calculated_at)
    same_period = _same_instant(left, right) if instant else _same_duration(left, right)
    if not same_period:
        return _unavailable(metric, formula, Reason.PERIOD_MISMATCH, (left, right), calculated_at)
    return left, right


def free_cash_flow(
    operating_cash_flow: MetricInput | None,
    capital_expenditures: MetricInput | None,
    calculated_at: datetime,
) -> DerivedValue:
    """OCF + capex: capex is stored negative (ADR-0020), so this is "cash in minus cash spent"."""

    formula = "operating_cash_flow + capital_expenditures"
    checked = _pair(
        "free_cash_flow_derived",
        formula,
        "operating_cash_flow",
        operating_cash_flow,
        "capital_expenditures",
        capital_expenditures,
        calculated_at,
        instant=False,
    )
    if isinstance(checked, DerivedValue):
        return checked
    ocf, capex = checked
    return _computed(
        "free_cash_flow_derived",
        formula,
        ocf.value + capex.value,
        ocf.unit,
        checked,
        calculated_at,
        like=ocf,
    )


def gross_profit(
    revenue: MetricInput | None, cost_of_revenue: MetricInput | None, calculated_at: datetime
) -> DerivedValue:
    formula = "revenue - cost_of_revenue"
    checked = _pair(
        "gross_profit_derived",
        formula,
        "revenue",
        revenue,
        "cost_of_revenue",
        cost_of_revenue,
        calculated_at,
        instant=False,
    )
    if isinstance(checked, DerivedValue):
        return checked
    rev, cost = checked
    return _computed(
        "gross_profit_derived",
        formula,
        rev.value - cost.value,
        rev.unit,
        checked,
        calculated_at,
        like=rev,
    )


def current_ratio(
    current_assets: MetricInput | None,
    current_liabilities: MetricInput | None,
    calculated_at: datetime,
) -> DerivedValue:
    formula = "current_assets / current_liabilities"
    checked = _pair(
        "current_ratio",
        formula,
        "current_assets",
        current_assets,
        "current_liabilities",
        current_liabilities,
        calculated_at,
        instant=True,
    )
    if isinstance(checked, DerivedValue):
        return checked
    assets, liabilities = checked
    if liabilities.value <= 0:
        return _unavailable(
            "current_ratio", formula, Reason.NON_POSITIVE_DENOMINATOR, checked, calculated_at
        )
    return _computed(
        "current_ratio",
        formula,
        _DIV.divide(assets.value, liabilities.value),
        "pure",
        checked,
        calculated_at,
        like=assets,
    )


def net_margin(
    net_income: MetricInput | None, revenue: MetricInput | None, calculated_at: datetime
) -> DerivedValue:
    formula = "net_income / revenue"
    checked = _pair(
        "net_margin",
        formula,
        "net_income",
        net_income,
        "revenue",
        revenue,
        calculated_at,
        instant=False,
    )
    if isinstance(checked, DerivedValue):
        return checked
    income, rev = checked
    if rev.value <= 0:
        return _unavailable(
            "net_margin", formula, Reason.NON_POSITIVE_DENOMINATOR, checked, calculated_at
        )
    return _computed(
        "net_margin",
        formula,
        _DIV.divide(income.value, rev.value),
        "pure",
        checked,
        calculated_at,
        like=income,
    )


def _growth(
    metric: str,
    expected_metric: str,
    expected_family: UnitFamily,
    current: MetricInput | None,
    prior: MetricInput | None,
    calculated_at: datetime,
) -> DerivedValue:
    formula = f"({expected_metric} - prior {expected_metric}) / prior {expected_metric}"
    _check_clock(calculated_at)
    _expect(current, expected_metric)
    _expect(prior, expected_metric)
    if current is None or prior is None:
        return _unavailable(metric, formula, Reason.MISSING_INPUT, (current, prior), calculated_at)
    if current.unit != prior.unit or classify_unit(current.unit).family is not expected_family:
        return _unavailable(metric, formula, Reason.UNIT_MISMATCH, (current, prior), calculated_at)
    if (
        current.semantics not in _COMPARABLE
        or current.semantics is not prior.semantics
        or current.period_end is None
        or prior.period_end is None
    ):
        return _unavailable(
            metric, formula, Reason.PERIOD_MISMATCH, (current, prior), calculated_at
        )
    days = (current.period_end - prior.period_end).days
    if not _YOY_DAYS[0] <= days <= _YOY_DAYS[1]:
        return _unavailable(
            metric, formula, Reason.PERIOD_MISMATCH, (current, prior), calculated_at
        )
    if prior.value <= 0:
        return _unavailable(
            metric, formula, Reason.NON_POSITIVE_BASE, (current, prior), calculated_at
        )
    return _computed(
        metric,
        formula,
        _DIV.divide(current.value - prior.value, prior.value),
        "pure",
        (current, prior),
        calculated_at,
        like=current,
    )


def revenue_growth_yoy(
    current: MetricInput | None, prior: MetricInput | None, calculated_at: datetime
) -> DerivedValue:
    return _growth(
        "revenue_growth_yoy", "revenue", UnitFamily.CURRENCY, current, prior, calculated_at
    )


def eps_growth_yoy(
    current: MetricInput | None, prior: MetricInput | None, calculated_at: datetime
) -> DerivedValue:
    """Growth of diluted EPS."""

    return _growth(
        "eps_growth_yoy", "diluted_eps", UnitFamily.PER_SHARE, current, prior, calculated_at
    )


def ttm(metric: str, quarters: Sequence[MetricInput], calculated_at: datetime) -> DerivedValue:
    """Trailing twelve months = Q0 + Q-1 + Q-2 + Q-3 of one additive currency flow metric.

    ``quarters`` are quarter-only facts (reported or derived); when more than four are given the
    four most recent are used. Withheld (UNAVAILABLE) unless the four are one metric, distinct,
    contiguous, one currency, one consolidation scope, and together span about a year.
    """

    _check_clock(calculated_at)
    result_metric = f"ttm_{metric}"
    formula = "Q0 + Q-1 + Q-2 + Q-3"
    definition = METRICS.get(metric)
    if definition is None:
        raise ValueError(f"unknown canonical metric {metric!r}")
    if definition.unit_family is not UnitFamily.CURRENCY or definition.period_type is not (
        PeriodType.DURATION
    ):
        # per-share values and share counts are not additive across quarters
        return _unavailable(result_metric, formula, Reason.NOT_ADDITIVE, quarters, calculated_at)
    if any(q.metric != metric or q.semantics is not PeriodSemantics.QUARTER_ONLY for q in quarters):
        return _unavailable(result_metric, formula, Reason.PERIOD_MISMATCH, quarters, calculated_at)
    if any(q.period_start is None or q.period_end is None for q in quarters):
        return _unavailable(result_metric, formula, Reason.PERIOD_MISMATCH, quarters, calculated_at)
    if len({q.period_end for q in quarters}) != len(quarters):
        return _unavailable(
            result_metric, formula, Reason.INCOMPATIBLE_PERIODS, quarters, calculated_at
        )
    if len(quarters) < 4:
        return _unavailable(result_metric, formula, Reason.MISSING_QUARTER, quarters, calculated_at)

    dated = sorted(
        ((q.period_start, q.period_end, q) for q in quarters if q.period_start and q.period_end),
        key=lambda item: item[1],
    )[-4:]
    chosen = [item[2] for item in dated]
    for (_, older_end, _), (newer_start, _, _) in zip(dated, dated[1:], strict=False):
        gap = (newer_start - older_end).days
        if gap < 0:
            return _unavailable(
                result_metric, formula, Reason.INCOMPATIBLE_PERIODS, chosen, calculated_at
            )
        if gap > _MAX_QUARTER_GAP_DAYS:
            return _unavailable(
                result_metric, formula, Reason.MISSING_QUARTER, chosen, calculated_at
            )
    if len({q.unit for q in chosen}) != 1 or classify_unit(chosen[0].unit).family is not (
        UnitFamily.CURRENCY
    ):
        return _unavailable(result_metric, formula, Reason.CURRENCY_MISMATCH, chosen, calculated_at)
    if len({q.consolidation_scope for q in chosen}) != 1:
        return _unavailable(
            result_metric, formula, Reason.CONSOLIDATION_MISMATCH, chosen, calculated_at
        )
    first_start, last_end = dated[0][0], dated[-1][1]
    if not _TTM_SPAN_DAYS[0] <= (last_end - first_start).days + 1 <= _TTM_SPAN_DAYS[1]:
        return _unavailable(
            result_metric, formula, Reason.FISCAL_CALENDAR_TRANSITION, chosen, calculated_at
        )
    derived = any(q.value_origin == "DERIVED" for q in chosen)
    return _computed(
        result_metric,
        formula,
        sum((q.value for q in chosen), Decimal(0)),
        chosen[0].unit,
        chosen,
        calculated_at,
        period=(first_start, last_end),
        flags=("INCLUDES_DERIVED_QUARTER",) if derived else (),
    )
