"""Reconciliation diagnostics (M8.59, M8.105 tests 86-87): a failure only flags."""

from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from trading_platform.fundamentals.normalization.metrics import MetricInput, Reason
from trading_platform.fundamentals.normalization.periods import PeriodSemantics
from trading_platform.fundamentals.normalization.reconciliation import (
    FAILED_FLAG,
    ReconStatus,
    Tolerance,
    reconcile_balance_sheet,
    reconcile_gross_profit,
)

NOW = datetime(2026, 10, 18, 12, 0, tzinfo=UTC)
KNOWN = datetime(2026, 2, 1, tzinfo=UTC)
DAY = date(2025, 12, 31)
YEAR = (date(2025, 1, 1), date(2025, 12, 31))


def bs(metric: str, value: str, *, day: date = DAY, unit: str = "USD", known=KNOWN):  # type: ignore[no-untyped-def]
    return MetricInput(
        metric=metric,
        unit=unit,
        value=Decimal(value),
        period_start=None,
        period_end=None,
        instant_date=day,
        semantics=PeriodSemantics.INSTANT,
        fact_id=f"{metric}:{day}",
        knowledge_start=known,
    )


def flow(metric: str, value: str, *, period: tuple[date, date] = YEAR, unit: str = "USD"):  # type: ignore[no-untyped-def]
    return MetricInput(
        metric=metric,
        unit=unit,
        value=Decimal(value),
        period_start=period[0],
        period_end=period[1],
        instant_date=None,
        semantics=PeriodSemantics.ANNUAL,
        fact_id=f"{metric}:{period[1]}",
        knowledge_start=KNOWN,
    )


def sheet(assets: str, liabilities: str, equity: str):  # type: ignore[no-untyped-def]
    return (
        bs("total_assets", assets),
        bs("total_liabilities", liabilities),
        bs("stockholders_equity", equity),
    )


# -- balance sheet (86, 87) -----------------------------------------------------------------------
def test_a_balanced_sheet_passes_with_a_zero_difference() -> None:  # 86
    a, liab, eq = sheet("1000", "600", "400")
    result = reconcile_balance_sheet(a, liab, eq, NOW)
    assert result.status is ReconStatus.PASSED and result.difference == Decimal(0)
    assert result.flags == () and result.instant_date == DAY
    assert result.input_fact_ids == (a.fact_id, liab.fact_id, eq.fact_id)


def test_rounding_inside_the_tolerance_still_passes() -> None:  # 86
    # reported in rounded millions: 1,000 vs 600 + 399.6 differs by 0.4 (0.04% of 1,000)
    result = reconcile_balance_sheet(*sheet("1000", "600", "399.6"), NOW)
    assert result.status is ReconStatus.PASSED and result.difference == Decimal("0.4")


def test_a_failure_only_flags_and_changes_nothing() -> None:  # 87
    a, liab, eq = sheet("1000", "600", "300")  # 100 short: e.g. non-controlling interest missing
    before = (a, liab, eq)
    result = reconcile_balance_sheet(a, liab, eq, NOW)
    assert result.status is ReconStatus.FAILED and result.difference == Decimal("100")
    assert result.flags == (FAILED_FLAG,)
    assert result.allowed == Decimal("1.000")  # 0.1% of 1,000
    assert (a, liab, eq) == before  # the facts are frozen and were never touched
    # the result states what was found; it offers no "corrected" value to use instead
    assert not {f.name for f in dataclasses.fields(result)} & {"corrected", "adjusted", "value"}


def test_negative_equity_balances_like_any_other_sign() -> None:
    result = reconcile_balance_sheet(*sheet("500", "700", "-200"), NOW)
    assert result.status is ReconStatus.PASSED


def test_the_tolerance_is_a_parameter() -> None:
    facts = sheet("1000", "600", "300")
    assert reconcile_balance_sheet(*facts, NOW, Tolerance(relative=Decimal("0.2"))).status is (
        ReconStatus.PASSED
    )
    assert reconcile_balance_sheet(*facts, NOW, Tolerance(absolute=Decimal(100))).status is (
        ReconStatus.PASSED
    )
    assert reconcile_balance_sheet(*facts, NOW, Tolerance(relative=Decimal(0))).status is (
        ReconStatus.FAILED
    )


def test_a_negative_tolerance_is_refused() -> None:
    with pytest.raises(ValueError):
        Tolerance(relative=Decimal("-0.1"))


# -- not comparable is not failed -----------------------------------------------------------------
def test_a_missing_operand_is_not_comparable_rather_than_failed() -> None:
    a, _, eq = sheet("1000", "600", "400")  # many filers never tag total liabilities
    result = reconcile_balance_sheet(a, None, eq, NOW)
    assert result.status is ReconStatus.NOT_COMPARABLE and result.reason is Reason.MISSING_INPUT
    assert result.flags == () and result.difference is None
    assert result.input_fact_ids == (a.fact_id, eq.fact_id)


def test_other_currencies_or_dates_are_not_comparable() -> None:
    a, liab, eq = sheet("1000", "600", "400")
    eur = bs("stockholders_equity", "400", unit="EUR")
    assert reconcile_balance_sheet(a, liab, eur, NOW).reason is Reason.UNIT_MISMATCH
    older = bs("stockholders_equity", "400", day=date(2025, 9, 30))
    assert reconcile_balance_sheet(a, liab, older, NOW).reason is Reason.PERIOD_MISMATCH


def test_the_wrong_metric_or_a_naive_clock_is_a_programming_error() -> None:
    a, liab, eq = sheet("1000", "600", "400")
    with pytest.raises(ValueError):
        reconcile_balance_sheet(liab, a, eq, NOW)
    with pytest.raises(ValueError):
        reconcile_balance_sheet(a, liab, eq, datetime(2026, 1, 1))


def test_the_result_is_only_knowable_once_every_input_was() -> None:
    a, liab, _ = sheet("1000", "600", "400")
    late = bs("stockholders_equity", "400", known=KNOWN + timedelta(days=30))
    assert reconcile_balance_sheet(a, liab, late, NOW).knowledge_start == KNOWN + timedelta(days=30)


# -- gross profit ---------------------------------------------------------------------------------
def test_reported_gross_profit_is_checked_against_revenue_minus_cost() -> None:
    ok = reconcile_gross_profit(
        flow("gross_profit", "360"), flow("revenue", "1000"), flow("cost_of_revenue", "640"), NOW
    )
    assert ok.status is ReconStatus.PASSED and ok.period_end == YEAR[1]
    bad = reconcile_gross_profit(
        flow("gross_profit", "300"), flow("revenue", "1000"), flow("cost_of_revenue", "640"), NOW
    )
    assert bad.status is ReconStatus.FAILED and bad.difference == Decimal("-60")
    assert bad.flags == (FAILED_FLAG,)


def test_gross_profit_needs_the_same_period_for_all_three() -> None:
    other = (date(2024, 1, 1), date(2024, 12, 31))
    result = reconcile_gross_profit(
        flow("gross_profit", "360"),
        flow("revenue", "1000", period=other),
        flow("cost_of_revenue", "640"),
        NOW,
    )
    assert result.status is ReconStatus.NOT_COMPARABLE and result.reason is Reason.PERIOD_MISMATCH
