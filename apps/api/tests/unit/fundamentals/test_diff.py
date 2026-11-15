"""Numeric filing comparison (M8.33, M8.34, M8.80, M8.81)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from trading_platform.fundamentals.diff import (
    Change,
    DiffMode,
    FactView,
    compare,
)

Q1 = (date(2026, 1, 1), date(2026, 3, 31))
Q2 = (date(2026, 4, 1), date(2026, 6, 30))
H1 = (date(2026, 1, 1), date(2026, 6, 30))
Q2_PRIOR_YEAR = (date(2025, 4, 1), date(2025, 6, 30))
N = iter(range(10_000))


def fact(
    metric: str = "revenue",
    value: str = "100",
    period: tuple[date, date] | None = Q1,
    *,
    unit: str = "USD",
    concept: str | None = "us-gaap:Revenues",
    origin: str = "REPORTED",
    semantics: str = "QUARTER_ONLY",
    instant: date | None = None,
) -> FactView:
    return FactView(
        metric=metric,
        unit=unit,
        value=Decimal(value),
        period_start=None if instant else (period[0] if period else None),
        period_end=None if instant else (period[1] if period else None),
        instant_date=instant,
        period_semantics="INSTANT" if instant else semantics,
        origin=origin,
        concept=concept,
        normalized_fact_id=f"n{next(N)}",
    )


def only(result) -> object:  # type: ignore[no-untyped-def]
    (line,) = result.lines
    return line


# -- same period across two filings: a restatement or an amendment ------------------------------
def test_a_restated_value_shows_the_absolute_and_percent_change() -> None:
    result = compare(DiffMode.FILING_VS_PREVIOUS_VERSION, [fact(value="95")], [fact(value="100")])
    line = only(result)
    assert line.change is Change.CHANGED
    assert line.absolute_change == Decimal(-5) and line.percent_change == Decimal(-5)
    assert (line.current.value, line.previous.value) == (Decimal(95), Decimal(100))


def test_an_unchanged_value_is_reported_unchanged_with_zero_change() -> None:
    line = only(compare(DiffMode.FILING_VS_PREVIOUS_VERSION, [fact()], [fact()]))
    assert (
        line.change is Change.UNCHANGED and line.absolute_change == 0 and line.percent_change == 0
    )


def test_a_fact_in_only_one_filing_is_added_or_removed_with_no_arithmetic() -> None:
    result = compare(
        DiffMode.AMENDMENT_DIFF,
        [fact("net_income", "9"), fact()],
        [fact("gross_profit", "4"), fact()],
    )
    kinds = {line.metric: line.change for line in result.lines}
    assert kinds == {
        "net_income": Change.ADDED,
        "gross_profit": Change.REMOVED,
        "revenue": Change.UNCHANGED,
    }
    assert result.counts() == {"CHANGED": 0, "UNCHANGED": 1, "ADDED": 1, "REMOVED": 1}
    for line in result.lines:
        if line.change in (Change.ADDED, Change.REMOVED):
            assert line.absolute_change is None and line.percent_change is None


def test_the_same_metric_in_different_periods_is_not_paired_in_a_same_period_comparison() -> None:
    result = compare(
        DiffMode.FILING_VS_PREVIOUS_VERSION, [fact(period=Q2, value="110")], [fact(period=Q1)]
    )
    assert sorted(line.change.value for line in result.lines) == ["ADDED", "REMOVED"]


def test_a_change_from_zero_has_no_percentage_and_says_why() -> None:
    line = only(compare(DiffMode.FILING_VS_PREVIOUS_VERSION, [fact(value="7")], [fact(value="0")]))
    assert line.absolute_change == Decimal(7) and line.percent_change is None
    assert "PREVIOUS_IS_ZERO" in line.flags


# -- context: a number change without it misleads ----------------------------------------------
def test_a_unit_change_is_reported_as_such_and_never_as_a_delta() -> None:
    result = compare(
        DiffMode.FILING_VS_PREVIOUS_VERSION,
        [fact(unit="EUR", value="90")],
        [fact(unit="USD", value="100")],
    )
    line = only(result)
    assert line.unit_changed and line.change is Change.CHANGED
    assert line.absolute_change is None and line.percent_change is None
    assert "UNIT_CHANGED_NO_COMPARISON" in line.flags
    assert any("changed unit" in w for w in result.warnings)


def test_a_changed_source_concept_is_flagged_and_warned_about() -> None:
    result = compare(
        DiffMode.FILING_VS_PREVIOUS_VERSION,
        [fact(concept="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax")],
        [fact(concept="us-gaap:Revenues")],
    )
    line = only(result)
    assert line.concept_changed and not line.custom_standard_changed
    assert any("concept behind some metrics changed" in w for w in result.warnings)


def test_a_tag_that_crossed_between_standard_and_custom_is_flagged() -> None:
    line = only(
        compare(
            DiffMode.FILING_VS_PREVIOUS_VERSION,
            [fact(concept="contoso:Revenue")],
            [fact(concept="us-gaap:Revenues")],
        )
    )
    assert line.concept_changed and line.custom_standard_changed


def test_a_filed_value_against_one_derived_here_is_said_so() -> None:
    line = only(
        compare(
            DiffMode.FILING_VS_PREVIOUS_VERSION,
            [fact(value="111")],
            [fact(value="110", origin="DERIVED", concept=None)],
        )
    )
    assert "ORIGIN_CHANGED" in line.flags and not line.concept_changed  # derived has no concept


def test_a_quarter_set_against_a_year_to_date_is_flagged_as_a_period_length_change() -> None:
    result = compare(
        DiffMode.PERIOD_OVER_PERIOD,
        [fact(period=H1, semantics="YTD_2Q", value="210")],
        [fact(period=Q1, value="100")],
        current_report_end=date(2026, 6, 30),
        previous_report_end=date(2026, 3, 31),
    )
    assert only(result).period_length_changed


# -- period over period and year over year ----------------------------------------------------
def test_period_over_period_sets_each_filings_own_period_against_the_other() -> None:
    result = compare(
        DiffMode.PERIOD_OVER_PERIOD,
        # the Q2 filing: this quarter and the prior-year comparative column
        [fact(period=Q2, value="110"), fact(period=Q2_PRIOR_YEAR, value="80")],
        # the Q1 filing: this quarter and the prior-year comparative column
        [
            fact(period=Q1, value="100"),
            fact(period=(date(2025, 1, 1), date(2025, 3, 31)), value="70"),
        ],
        current_report_end=date(2026, 6, 30),
        previous_report_end=date(2026, 3, 31),
    )
    line = only(result)  # only the reporting periods are compared: comparatives are left alone
    assert (line.current.value, line.previous.value) == (Decimal(110), Decimal(100))
    assert line.absolute_change == Decimal(10) and line.percent_change == Decimal(10)
    assert result.warnings == ()


def test_year_over_year_warns_when_the_periods_are_not_a_year_apart() -> None:
    quarter_apart = compare(
        DiffMode.YEAR_OVER_YEAR,
        [fact(period=Q2, value="110")],
        [fact(period=Q1, value="100")],
        current_report_end=date(2026, 6, 30),
        previous_report_end=date(2026, 3, 31),
    )
    assert any("not about a year" in w for w in quarter_apart.warnings)
    a_year_apart = compare(
        DiffMode.YEAR_OVER_YEAR,
        [fact(period=Q2, value="110")],
        [fact(period=Q2_PRIOR_YEAR, value="80")],
        current_report_end=date(2026, 6, 30),
        previous_report_end=date(2025, 6, 30),
    )
    assert a_year_apart.warnings == ()
    assert only(a_year_apart).percent_change == Decimal("37.5")


def test_a_comparison_that_runs_backwards_in_time_says_so() -> None:
    result = compare(
        DiffMode.PERIOD_OVER_PERIOD,
        [fact(period=Q1)],
        [fact(period=Q2)],
        current_report_end=date(2026, 3, 31),
        previous_report_end=date(2026, 6, 30),
    )
    assert any("backwards in time" in w for w in result.warnings)


def test_without_a_report_date_the_latest_period_a_filing_reaches_is_used() -> None:
    result = compare(
        DiffMode.PERIOD_OVER_PERIOD,
        [fact(period=Q2, value="110"), fact(period=Q2_PRIOR_YEAR, value="80")],
        [fact(period=Q1, value="100")],
    )
    assert only(result).current.value == Decimal(110)


def test_balance_sheet_dates_compare_by_their_instant() -> None:
    result = compare(
        DiffMode.PERIOD_OVER_PERIOD,
        [fact("total_assets", "900", instant=date(2026, 6, 30), concept="us-gaap:Assets")],
        [fact("total_assets", "800", instant=date(2026, 3, 31), concept="us-gaap:Assets")],
        current_report_end=date(2026, 6, 30),
        previous_report_end=date(2026, 3, 31),
    )
    assert only(result).absolute_change == Decimal(100)


def test_nothing_to_compare_is_a_warning_not_an_empty_success() -> None:
    result = compare(DiffMode.FILING_VS_PREVIOUS_VERSION, [], [])
    assert result.lines == () and any("no normalized facts" in w for w in result.warnings)


def test_the_result_is_ordered_and_does_not_depend_on_input_order() -> None:
    a = [fact("net_income", "9"), fact("revenue", "95"), fact("gross_profit", "4")]
    b = [fact("revenue", "100"), fact("gross_profit", "4"), fact("net_income", "8")]
    forward = compare(DiffMode.FILING_VS_PREVIOUS_VERSION, a, b)
    backward = compare(DiffMode.FILING_VS_PREVIOUS_VERSION, list(reversed(a)), list(reversed(b)))
    assert [ln.metric for ln in forward.lines] == ["gross_profit", "net_income", "revenue"]
    assert [ln.metric for ln in forward.lines] == [ln.metric for ln in backward.lines]
    assert [ln.absolute_change for ln in forward.lines] == [
        ln.absolute_change for ln in backward.lines
    ]


def test_within_a_metric_compared_pairs_come_before_what_is_only_on_one_side() -> None:
    older = (date(2025, 1, 1), date(2025, 12, 31))
    result = compare(
        DiffMode.FILING_VS_PREVIOUS_VERSION,
        [fact(period=Q1, value="95")],
        [fact(period=Q1, value="100"), fact(period=older, semantics="ANNUAL", value="460")],
    )
    assert [ln.change for ln in result.lines] == [Change.CHANGED, Change.REMOVED]


def test_a_quarter_is_paired_with_the_quarter_not_the_year_ending_the_same_day() -> None:
    year = (date(2025, 1, 1), date(2025, 12, 31))
    q4 = (date(2025, 10, 1), date(2025, 12, 31))
    for previous in (
        [fact(period=year, semantics="ANNUAL", value="460"), fact(period=q4, value="130")],
        [fact(period=q4, value="130"), fact(period=year, semantics="ANNUAL", value="460")],
    ):
        result = compare(
            DiffMode.PERIOD_OVER_PERIOD,
            [fact(period=(date(2026, 1, 1), date(2026, 3, 31)), value="140")],
            previous,
            current_report_end=date(2026, 3, 31),
            previous_report_end=date(2025, 12, 31),
        )
        paired = [ln for ln in result.lines if ln.current is not None and ln.previous is not None]
        [line] = paired
        assert line.previous.value == Decimal(130) and not line.period_length_changed
        removed = [ln for ln in result.lines if ln.change is Change.REMOVED]
        assert [ln.previous.value for ln in removed] == [Decimal(460)]  # the year is left over


def test_a_percentage_prints_the_same_way_every_time_and_extremes_do_not_raise() -> None:
    rounded = only(
        compare(DiffMode.FILING_VS_PREVIOUS_VERSION, [fact(value="100")], [fact(value="95")])
    )
    assert rounded.percent_change == Decimal("5.263158")  # six places, no trailing zeros
    whole = only(
        compare(DiffMode.FILING_VS_PREVIOUS_VERSION, [fact(value="150")], [fact(value="100")])
    )
    assert format(whole.percent_change, "f") == "50"
    huge = only(
        compare(
            DiffMode.FILING_VS_PREVIOUS_VERSION, [fact(value="1" + "0" * 40)], [fact(value="1")]
        )
    )
    assert huge.percent_change is not None and huge.change is Change.CHANGED
