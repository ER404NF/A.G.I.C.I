"""Derived fundamentals and TTM (M8.37, M8.38, M8.105 tests 88-100; rules in ADR-0020)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from trading_platform.fundamentals.normalization.metrics import (
    FORMULA_VERSION,
    DerivedStatus,
    MetricInput,
    Reason,
    current_ratio,
    eps_growth_yoy,
    free_cash_flow,
    gross_profit,
    net_margin,
    revenue_growth_yoy,
    ttm,
)
from trading_platform.fundamentals.normalization.periods import PeriodSemantics

NOW = datetime(2026, 10, 18, 12, 0, tzinfo=UTC)
KNOWN = datetime(2026, 2, 1, tzinfo=UTC)

# calendar-2025 quarters
Q = [
    (date(2025, 1, 1), date(2025, 3, 31)),
    (date(2025, 4, 1), date(2025, 6, 30)),
    (date(2025, 7, 1), date(2025, 9, 30)),
    (date(2025, 10, 1), date(2025, 12, 31)),
]


def flow(
    metric: str,
    value: str,
    period: tuple[date, date] = Q[3],
    *,
    unit: str = "USD",
    semantics: PeriodSemantics = PeriodSemantics.QUARTER_ONLY,
    fact_id: str | None = None,
    known: datetime = KNOWN,
    origin: str = "REPORTED",
    scope: str | None = None,
) -> MetricInput:
    return MetricInput(
        metric=metric,
        unit=unit,
        value=Decimal(value),
        period_start=period[0],
        period_end=period[1],
        instant_date=None,
        semantics=semantics,
        fact_id=fact_id or f"{metric}:{period[1]}",
        knowledge_start=known,
        value_origin=origin,
        consolidation_scope=scope,
    )


def instant(metric: str, value: str, day: date = date(2025, 12, 31), **kw: object) -> MetricInput:
    return MetricInput(
        metric=metric,
        unit=str(kw.get("unit", "USD")),
        value=Decimal(value),
        period_start=None,
        period_end=None,
        instant_date=day,
        semantics=PeriodSemantics.INSTANT,
        fact_id=f"{metric}:{day}",
        knowledge_start=KNOWN,
    )


def quarters(metric: str = "revenue", values: tuple[str, ...] = ("10", "20", "30", "40"), **kw):  # type: ignore[no-untyped-def]
    return [flow(metric, v, p, **kw) for v, p in zip(values, Q, strict=True)]


# -- free cash flow / gross profit (88, 89) -------------------------------------------------------
def test_free_cash_flow_adds_the_negative_capex_and_links_both_inputs() -> None:
    ocf = flow("operating_cash_flow", "500")
    capex = flow("capital_expenditures", "-120")  # an outflow is NEGATIVE (ADR-0020)
    result = free_cash_flow(ocf, capex, NOW)
    assert result.status is DerivedStatus.COMPUTED and result.value == Decimal("380")
    assert result.metric == "free_cash_flow_derived" and result.unit == "USD"
    assert result.input_fact_ids == (ocf.fact_id, capex.fact_id)  # 100: every input linked
    assert result.formula == "operating_cash_flow + capital_expenditures"
    assert (result.period_start, result.period_end) == Q[3]


def test_gross_profit_is_revenue_minus_cost_of_revenue() -> None:
    result = gross_profit(flow("revenue", "1000"), flow("cost_of_revenue", "640"), NOW)
    assert result.status is DerivedStatus.COMPUTED and result.value == Decimal("360")
    assert result.metric == "gross_profit_derived"


# -- ratios: a zero (or negative) denominator is unavailable, never a number (90, 91) -------------
def test_current_ratio_divides_assets_by_liabilities() -> None:
    result = current_ratio(
        instant("current_assets", "300"), instant("current_liabilities", "200"), NOW
    )
    assert result.value == Decimal("1.5") and result.unit == "pure"
    assert result.instant_date == date(2025, 12, 31)


@pytest.mark.parametrize("liabilities", ["0", "-5"])
def test_current_ratio_with_a_non_positive_denominator_is_unavailable(liabilities: str) -> None:
    result = current_ratio(
        instant("current_assets", "300"), instant("current_liabilities", liabilities), NOW
    )
    assert result.status is DerivedStatus.UNAVAILABLE and result.value is None
    assert result.reason is Reason.NON_POSITIVE_DENOMINATOR


def test_net_margin_divides_income_by_revenue() -> None:
    result = net_margin(flow("net_income", "25"), flow("revenue", "200"), NOW)
    assert result.value == Decimal("0.125")


@pytest.mark.parametrize("revenue", ["0", "-1"])
def test_net_margin_with_a_non_positive_revenue_is_unavailable(revenue: str) -> None:
    result = net_margin(flow("net_income", "25"), flow("revenue", revenue), NOW)
    assert result.status is DerivedStatus.UNAVAILABLE
    assert result.reason is Reason.NON_POSITIVE_DENOMINATOR


def test_a_loss_is_a_negative_margin_not_a_refusal() -> None:
    result = net_margin(flow("net_income", "-50"), flow("revenue", "200"), NOW)
    assert result.status is DerivedStatus.COMPUTED and result.value == Decimal("-0.25")


# -- year-over-year growth (92, 93) ---------------------------------------------------------------
def prior_year(period: tuple[date, date]) -> tuple[date, date]:
    return (period[0].replace(year=period[0].year - 1), period[1].replace(year=period[1].year - 1))


def test_revenue_growth_compares_the_same_period_one_year_apart() -> None:
    current = flow("revenue", "120", Q[3])
    prior = flow("revenue", "100", prior_year(Q[3]))
    result = revenue_growth_yoy(current, prior, NOW)
    assert result.value == Decimal("0.2")
    assert result.input_fact_ids == (current.fact_id, prior.fact_id)


@pytest.mark.parametrize("base", ["0", "-10"])
def test_growth_off_a_zero_or_negative_base_is_unavailable(base: str) -> None:
    result = revenue_growth_yoy(
        flow("revenue", "120", Q[3]), flow("revenue", base, prior_year(Q[3])), NOW
    )
    assert result.status is DerivedStatus.UNAVAILABLE and result.reason is Reason.NON_POSITIVE_BASE


def test_growth_refuses_periods_that_are_not_a_year_apart_or_not_the_same_kind() -> None:
    not_a_year = revenue_growth_yoy(flow("revenue", "120", Q[3]), flow("revenue", "100", Q[2]), NOW)
    assert not_a_year.reason is Reason.PERIOD_MISMATCH
    annual = flow("revenue", "100", prior_year(Q[3]), semantics=PeriodSemantics.ANNUAL)
    kind = revenue_growth_yoy(flow("revenue", "120", Q[3]), annual, NOW)
    assert kind.reason is Reason.PERIOD_MISMATCH


def test_eps_growth_needs_per_share_units() -> None:
    cur = flow("diluted_eps", "1.20", Q[3], unit="USD/shares")
    prior = flow("diluted_eps", "1.00", prior_year(Q[3]), unit="USD/shares")
    assert eps_growth_yoy(cur, prior, NOW).value == Decimal("0.2")
    bad = flow("diluted_eps", "1.20", Q[3], unit="USD")
    assert eps_growth_yoy(bad, prior, NOW).reason is Reason.UNIT_MISMATCH


# -- shared refusals ------------------------------------------------------------------------------
def test_a_missing_input_is_unavailable_and_still_lists_the_inputs_it_had() -> None:
    ocf = flow("operating_cash_flow", "500")
    result = free_cash_flow(ocf, None, NOW)
    assert result.reason is Reason.MISSING_INPUT and result.value is None
    assert result.input_fact_ids == (ocf.fact_id,)


def test_mismatched_units_or_periods_are_refused_not_converted() -> None:
    eur = flow("capital_expenditures", "-1", unit="EUR")
    assert free_cash_flow(flow("operating_cash_flow", "5"), eur, NOW).reason is Reason.UNIT_MISMATCH
    other = flow("capital_expenditures", "-1", Q[2])
    assert free_cash_flow(flow("operating_cash_flow", "5"), other, NOW).reason is (
        Reason.PERIOD_MISMATCH
    )


def test_a_balance_sheet_ratio_needs_the_same_instant() -> None:
    result = current_ratio(
        instant("current_assets", "3", date(2025, 12, 31)),
        instant("current_liabilities", "2", date(2025, 9, 30)),
        NOW,
    )
    assert result.reason is Reason.PERIOD_MISMATCH


def test_the_wrong_metric_is_a_programming_error() -> None:
    with pytest.raises(ValueError):
        free_cash_flow(flow("revenue", "1"), flow("capital_expenditures", "-1"), NOW)


def test_a_naive_clock_is_refused() -> None:
    with pytest.raises(ValueError):
        free_cash_flow(None, None, datetime(2026, 1, 1))


def test_a_derived_value_is_only_knowable_once_every_input_was() -> None:
    early = flow("operating_cash_flow", "500", known=KNOWN)
    late = flow("capital_expenditures", "-100", known=KNOWN + timedelta(days=40))
    result = free_cash_flow(early, late, NOW)
    assert result.knowledge_start == KNOWN + timedelta(days=40)


def test_every_result_carries_the_formula_version_and_the_calculation_time() -> None:  # 99
    computed = net_margin(flow("net_income", "1"), flow("revenue", "2"), NOW)
    refused = net_margin(None, flow("revenue", "2"), NOW)
    for result in (computed, refused):
        assert result.formula_version == FORMULA_VERSION and result.calculated_at == NOW


# -- TTM (94-98) ----------------------------------------------------------------------------------
def test_ttm_sums_four_compatible_quarters() -> None:  # 94
    qs = quarters()
    result = ttm("revenue", qs, NOW)
    assert result.status is DerivedStatus.COMPUTED and result.value == Decimal("100")
    assert result.metric == "ttm_revenue" and result.formula == "Q0 + Q-1 + Q-2 + Q-3"
    assert result.input_fact_ids == tuple(q.fact_id for q in qs)
    assert (result.period_start, result.period_end) == (Q[0][0], Q[3][1])
    assert result.flags == ()


def test_ttm_uses_the_four_most_recent_quarters_in_any_input_order() -> None:
    older = flow("revenue", "999", (date(2024, 10, 1), date(2024, 12, 31)))
    result = ttm("revenue", [older, *reversed(quarters())], NOW)
    assert result.value == Decimal("100") and older.fact_id not in result.input_fact_ids


def test_ttm_with_a_missing_quarter_is_rejected() -> None:  # 95
    three = quarters()[:3]
    assert ttm("revenue", three, NOW).reason is Reason.MISSING_QUARTER
    gap = [
        *quarters()[:2],
        quarters()[3],
        flow("revenue", "5", (date(2024, 10, 1), date(2024, 12, 31))),
    ]
    assert ttm("revenue", gap, NOW).reason is Reason.MISSING_QUARTER  # Q3 is absent


def test_ttm_across_a_currency_change_is_rejected() -> None:  # 96
    qs = quarters()
    qs[1] = flow("revenue", "20", Q[1], unit="EUR")
    assert ttm("revenue", qs, NOW).reason is Reason.CURRENCY_MISMATCH


def test_ttm_across_a_consolidation_scope_change_is_rejected() -> None:  # 97
    qs = [
        flow("revenue", v, p, scope=s)
        for v, p, s in zip(
            ("10", "20", "30", "40"),
            Q,
            ("CONSOLIDATED", "CONSOLIDATED", "SOLO", "CONSOLIDATED"),
            strict=True,
        )
    ]
    assert ttm("revenue", qs, NOW).reason is Reason.CONSOLIDATION_MISMATCH
    mixed = quarters()
    mixed[0] = flow("revenue", "10", Q[0], scope="CONSOLIDATED")  # stated vs not stated
    assert ttm("revenue", mixed, NOW).reason is Reason.CONSOLIDATION_MISMATCH


def test_ttm_across_an_unreconciled_fiscal_calendar_transition_is_withheld() -> None:  # 98
    # a 5-month stub quarter: contiguous and one currency, but the four do not span ~a year
    stub = [
        flow("revenue", "10", (date(2025, 1, 1), date(2025, 3, 31))),
        flow("revenue", "20", (date(2025, 4, 1), date(2025, 6, 30))),
        flow("revenue", "30", (date(2025, 7, 1), date(2025, 9, 30))),
        flow("revenue", "40", (date(2025, 10, 1), date(2026, 2, 28))),
    ]
    result = ttm("revenue", stub, NOW)
    assert result.status is DerivedStatus.UNAVAILABLE
    assert result.reason is Reason.FISCAL_CALENDAR_TRANSITION and result.value is None


def test_ttm_covers_a_52_53_week_fiscal_year() -> None:
    weeks = [
        flow("revenue", "10", (date(2025, 2, 2), date(2025, 5, 3))),
        flow("revenue", "20", (date(2025, 5, 4), date(2025, 8, 2))),
        flow("revenue", "30", (date(2025, 8, 3), date(2025, 11, 1))),
        flow("revenue", "40", (date(2025, 11, 2), date(2026, 1, 31))),
    ]
    assert ttm("revenue", weeks, NOW).value == Decimal("100")


def test_ttm_flags_a_derived_quarter_input() -> None:
    qs = quarters()
    qs[1] = flow("revenue", "20", Q[1], origin="DERIVED")
    assert ttm("revenue", qs, NOW).flags == ("INCLUDES_DERIVED_QUARTER",)


def test_ttm_never_sums_per_share_values_or_share_counts() -> None:
    eps = quarters("diluted_eps", ("1", "1", "1", "1"), unit="USD/shares")
    assert ttm("diluted_eps", eps, NOW).reason is Reason.NOT_ADDITIVE
    shares = quarters("weighted_average_diluted_shares", ("5", "5", "5", "5"), unit="shares")
    assert ttm("weighted_average_diluted_shares", shares, NOW).reason is Reason.NOT_ADDITIVE


def test_ttm_refuses_year_to_date_facts_overlaps_and_duplicates() -> None:
    qs = quarters()
    qs[2] = flow(
        "revenue", "30", (date(2025, 1, 1), date(2025, 9, 30)), semantics=PeriodSemantics.YTD_3Q
    )
    assert ttm("revenue", qs, NOW).reason is Reason.PERIOD_MISMATCH
    duplicate = [*quarters(), flow("revenue", "41", Q[3], fact_id="dup")]
    assert ttm("revenue", duplicate, NOW).reason is Reason.INCOMPATIBLE_PERIODS
    overlap = quarters()
    overlap[2] = flow("revenue", "30", (date(2025, 6, 1), date(2025, 9, 30)))
    assert ttm("revenue", overlap, NOW).reason is Reason.INCOMPATIBLE_PERIODS


def test_ttm_knowledge_start_is_the_latest_input() -> None:
    qs = quarters()
    qs[3] = flow("revenue", "40", Q[3], known=KNOWN + timedelta(days=90))
    assert ttm("revenue", qs, NOW).knowledge_start == KNOWN + timedelta(days=90)


def test_ttm_of_an_unknown_metric_is_a_programming_error() -> None:
    with pytest.raises(ValueError):
        ttm("not_a_metric", quarters(), NOW)
