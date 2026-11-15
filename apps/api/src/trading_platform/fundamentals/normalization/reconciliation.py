"""Reconciliation diagnostics (M8.59): accounting identities used as CHECKS, never as truth.

    Assets            ~ Liabilities + Equity
    Gross profit      ~ Revenue - Cost of revenue

A failed check only FLAGS (``RECONCILIATION_FAILED``): the result carries the difference and the
tolerance that applied so someone can investigate the mapping or the context (an equity concept
that includes or excludes non-controlling interest is the usual cause), and no filed or canonical
value is ever changed to make an equation balance. Inputs that cannot be compared (a missing
operand, another currency, another date or period) give NOT_COMPARABLE with the reason - that is
different from FAILED and must not be counted as one.

The spec's third example, "cash ending ~ cash beginning + net cash change", is not built: the
canonical dictionary has no net-change-in-cash metric yet (M8.59 itself says "when comparable").

Tolerance "depends on source rounding/scale" (M8.59). The XBRL ``decimals`` that would state the
scale are not carried by the SEC companyfacts source (M8.18), so the default is a project choice:
0.1% of the larger side of the equation, with an optional absolute floor. It is a parameter, not a
constant of nature.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from trading_platform.fundamentals.normalization.metrics import MetricInput, Reason
from trading_platform.fundamentals.normalization.units import UnitFamily, classify_unit

FAILED_FLAG = "RECONCILIATION_FAILED"


class ReconStatus(StrEnum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    NOT_COMPARABLE = "NOT_COMPARABLE"


@dataclass(frozen=True)
class Tolerance:
    relative: Decimal = Decimal("0.001")  # of the larger absolute side
    absolute: Decimal = Decimal(0)  # floor, in the facts' own unit

    def __post_init__(self) -> None:
        if self.relative < 0 or self.absolute < 0:
            raise ValueError("a tolerance cannot be negative")

    def allowed(self, left: Decimal, right: Decimal) -> Decimal:
        return max(self.absolute, self.relative * max(abs(left), abs(right)))


@dataclass(frozen=True)
class ReconciliationResult:
    check: str
    equation: str
    status: ReconStatus
    difference: Decimal | None  # left side minus right side, as computed from the facts
    allowed: Decimal | None  # the largest |difference| that still passes
    reason: Reason | None  # why NOT_COMPARABLE
    input_fact_ids: tuple[str, ...]
    calculated_at: datetime
    knowledge_start: datetime | None
    flags: tuple[str, ...] = ()
    period_start: date | None = None
    period_end: date | None = None
    instant_date: date | None = None


def _expect(fact: MetricInput | None, metric: str) -> None:
    if fact is not None and fact.metric != metric:
        raise ValueError(f"expected a {metric!r} fact, got {fact.metric!r}")


def _result(
    check: str,
    equation: str,
    status: ReconStatus,
    inputs: Sequence[MetricInput | None],
    calculated_at: datetime,
    *,
    like: MetricInput | None = None,
    difference: Decimal | None = None,
    allowed: Decimal | None = None,
    reason: Reason | None = None,
) -> ReconciliationResult:
    present = [i for i in inputs if i is not None]
    return ReconciliationResult(
        check=check,
        equation=equation,
        status=status,
        difference=difference,
        allowed=allowed,
        reason=reason,
        input_fact_ids=tuple(i.fact_id for i in present),
        calculated_at=calculated_at,
        knowledge_start=max((i.knowledge_start for i in present), default=None),
        flags=(FAILED_FLAG,) if status is ReconStatus.FAILED else (),
        period_start=like.period_start if like else None,
        period_end=like.period_end if like else None,
        instant_date=like.instant_date if like else None,
    )


def _comparable(
    check: str,
    equation: str,
    facts: Sequence[MetricInput | None],
    calculated_at: datetime,
    *,
    instant: bool,
) -> ReconciliationResult | list[MetricInput]:
    """A NOT_COMPARABLE result when the facts cannot sit in one equation, else the facts."""

    if calculated_at.tzinfo is None:
        raise ValueError("calculated_at must be timezone-aware")

    def refuse(reason: Reason) -> ReconciliationResult:
        return _result(
            check, equation, ReconStatus.NOT_COMPARABLE, facts, calculated_at, reason=reason
        )

    present = [f for f in facts if f is not None]
    if len(present) != len(facts):
        return refuse(Reason.MISSING_INPUT)
    first = present[0]
    if any(
        f.unit != first.unit or classify_unit(f.unit).family is not UnitFamily.CURRENCY
        for f in present
    ):
        return refuse(Reason.UNIT_MISMATCH)
    if instant:
        same = first.instant_date is not None and all(
            f.instant_date == first.instant_date for f in present
        )
    else:
        same = (
            first.period_start is not None
            and first.period_end is not None
            and all(
                (f.period_start, f.period_end, f.semantics)
                == (first.period_start, first.period_end, first.semantics)
                for f in present
            )
        )
    return present if same else refuse(Reason.PERIOD_MISMATCH)


def _judge(
    check: str,
    equation: str,
    facts: Sequence[MetricInput],
    left: Decimal,
    right: Decimal,
    tolerance: Tolerance,
    calculated_at: datetime,
) -> ReconciliationResult:
    difference = left - right
    allowed = tolerance.allowed(left, right)
    status = ReconStatus.PASSED if abs(difference) <= allowed else ReconStatus.FAILED
    return _result(
        check,
        equation,
        status,
        facts,
        calculated_at,
        like=facts[0],
        difference=difference,
        allowed=allowed,
    )


def reconcile_balance_sheet(
    total_assets: MetricInput | None,
    total_liabilities: MetricInput | None,
    stockholders_equity: MetricInput | None,
    calculated_at: datetime,
    tolerance: Tolerance | None = None,
) -> ReconciliationResult:
    equation = "total_assets ~ total_liabilities + stockholders_equity"
    facts = (total_assets, total_liabilities, stockholders_equity)
    _expect(total_assets, "total_assets")
    _expect(total_liabilities, "total_liabilities")
    _expect(stockholders_equity, "stockholders_equity")
    checked = _comparable("BALANCE_SHEET", equation, facts, calculated_at, instant=True)
    if isinstance(checked, ReconciliationResult):
        return checked
    assets, liabilities, equity = checked
    return _judge(
        "BALANCE_SHEET",
        equation,
        checked,
        assets.value,
        liabilities.value + equity.value,
        tolerance or Tolerance(),
        calculated_at,
    )


def reconcile_gross_profit(
    gross_profit: MetricInput | None,
    revenue: MetricInput | None,
    cost_of_revenue: MetricInput | None,
    calculated_at: datetime,
    tolerance: Tolerance | None = None,
) -> ReconciliationResult:
    """The REPORTED gross profit against revenue minus cost of revenue."""

    equation = "gross_profit ~ revenue - cost_of_revenue"
    facts = (gross_profit, revenue, cost_of_revenue)
    _expect(gross_profit, "gross_profit")
    _expect(revenue, "revenue")
    _expect(cost_of_revenue, "cost_of_revenue")
    checked = _comparable("GROSS_PROFIT", equation, facts, calculated_at, instant=False)
    if isinstance(checked, ReconciliationResult):
        return checked
    reported, rev, cost = checked
    return _judge(
        "GROSS_PROFIT",
        equation,
        checked,
        reported.value,
        rev.value - cost.value,
        tolerance or Tolerance(),
        calculated_at,
    )
