"""How price responded to an event (M9.24), as a pure function: hand-computed bars, one rule
at a time."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import pytest

from trading_platform.news.event_outcomes import (
    NS,
    Outcomes,
    Reason,
    compute_outcomes,
)

MIN = 60 * NS
T0 = 1_800_000_000 * NS  # an arbitrary whole-minute instant, in nanoseconds


@dataclass(frozen=True)
class B:
    bar_start_ns: int
    bar_end_ns: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


def bar(
    minute: int,
    o: float,
    c: float,
    *,
    h: float | None = None,
    low: float | None = None,
    v: float = 10,
    tf: int = 60,
) -> B:  # noqa: E741
    start = T0 + minute * MIN
    return B(
        start,
        start + tf * NS,
        Decimal(str(o)),
        Decimal(str(h if h is not None else max(o, c))),
        Decimal(str(low if low is not None else min(o, c))),
        Decimal(str(c)),
        Decimal(str(v)),
    )


def ramp(
    first: int, count: int, start_price: float = 100.0, step: float = 0.1, v: float = 10
) -> list[B]:
    """One-minute bars whose close rises by ``step`` each minute, opening at the previous close."""

    out = []
    for i in range(count):
        price = round(start_price + step * i, 6)
        out.append(bar(first + i, price, round(price + step, 6), v=v))
    return out


def horizon(outcomes: Outcomes, label: str):  # type: ignore[no-untyped-def]
    return next(h for h in outcomes.horizons if h.label == label)


# ---- entry ---------------------------------------------------------------------------------


def test_entry_is_the_open_of_the_first_bar_that_starts_at_or_after_the_event() -> None:
    bars = ramp(0, 10)
    outcomes = compute_outcomes(T0 + 3 * MIN, bars, 60)  # known exactly as the 4th bar opens
    assert outcomes.entry is not None
    assert outcomes.entry.start_ns == T0 + 3 * MIN and outcomes.entry.price == Decimal("100.3")
    assert outcomes.entry.delay_seconds == 0


def test_a_bar_already_open_when_the_event_was_known_is_never_the_entry() -> None:
    bars = ramp(0, 10)
    outcomes = compute_outcomes(T0 + 3 * MIN + 1, bars, 60)  # one nanosecond into the 4th bar
    assert outcomes.entry is not None
    assert outcomes.entry.start_ns == T0 + 4 * MIN and outcomes.entry.price == Decimal("100.4")
    assert outcomes.entry.delay_seconds == pytest.approx(59.999999999)


def test_news_known_over_a_closed_market_is_entered_at_the_next_open_and_says_how_late() -> None:
    friday = ramp(0, 5)
    monday = ramp(60 * 24 * 3, 5, start_price=101.0)  # three days later
    outcomes = compute_outcomes(T0 + 10 * MIN, [*friday, *monday], 60)
    assert outcomes.entry is not None
    assert outcomes.entry.start_ns == T0 + 60 * 24 * 3 * MIN
    assert outcomes.entry.delay_seconds == (60 * 24 * 3 - 10) * 60


def test_with_no_bar_after_the_event_nothing_is_measured_and_every_part_says_why() -> None:
    outcomes = compute_outcomes(T0 + 99 * MIN, ramp(0, 10), 60)
    assert outcomes.entry is None and outcomes.entry_reason is Reason.NO_BAR_AFTER_EVENT
    assert all(h.result.value is None for h in outcomes.horizons)
    assert {h.result.reason for h in outcomes.horizons} == {Reason.NO_BAR_AFTER_EVENT}
    assert outcomes.excursion is None
    assert outcomes.volume.ratio.reason is Reason.NO_BAR_AFTER_EVENT
    assert outcomes.volatility.ratio.reason is Reason.NO_BAR_AFTER_EVENT


def test_bars_given_out_of_order_give_the_same_answer() -> None:
    bars = ramp(0, 90)
    assert compute_outcomes(T0 + 5 * MIN, bars, 60) == compute_outcomes(
        T0 + 5 * MIN, list(reversed(bars)), 60
    )


# ---- returns -------------------------------------------------------------------------------


def test_each_horizon_is_the_close_of_the_last_bar_that_ended_by_then_over_the_entry() -> None:
    outcomes = compute_outcomes(T0, ramp(0, 90), 60)  # entry open 100.0, closes 100.1, 100.2 ...
    assert horizon(outcomes, "+1m").result.value == pytest.approx(100.1 / 100.0 - 1)
    assert horizon(outcomes, "+5m").result.value == pytest.approx(100.5 / 100.0 - 1)
    assert horizon(outcomes, "+15m").result.value == pytest.approx(101.5 / 100.0 - 1)
    assert horizon(outcomes, "+1h").result.value == pytest.approx(106.0 / 100.0 - 1)
    assert horizon(outcomes, "+1h").price_at_ns == T0 + 60 * MIN


def test_a_horizon_far_beyond_the_last_bar_is_a_gap_not_a_carried_price() -> None:
    outcomes = compute_outcomes(T0, ramp(0, 10), 60)
    late = horizon(outcomes, "+1h")
    # ten minutes of bars cannot answer an hour: the nearest bar is fifty minutes away
    assert late.result.value is None and late.result.reason is Reason.GAP_AT_HORIZON
    assert late.price_at_ns is None


def test_a_bar_as_long_as_the_horizon_answers_it_and_a_shorter_horizon_it_cannot() -> None:
    outcomes = compute_outcomes(T0, [bar(0, 100, 101, tf=3600)], 3600)
    assert horizon(outcomes, "+1h").result.value == pytest.approx(0.01)  # the hour bar has ended
    assert horizon(outcomes, "+1m").result.reason is Reason.BARS_LONGER_THAN_HORIZON


def test_a_gap_larger_than_one_bar_at_the_horizon_is_a_gap_not_a_carried_price() -> None:
    bars = [*ramp(0, 6), *ramp(30, 40, start_price=105.0)]  # nothing between minute 6 and 30
    outcomes = compute_outcomes(T0, bars, 60)
    assert horizon(outcomes, "+5m").result.value == pytest.approx(100.5 / 100.0 - 1)
    assert horizon(outcomes, "+15m").result.reason is Reason.GAP_AT_HORIZON
    assert horizon(outcomes, "+1h").result.value is not None  # bars exist again by then


def test_a_missing_single_bar_within_one_bar_length_of_the_horizon_is_tolerated() -> None:
    bars = [b for b in ramp(0, 10) if b.bar_start_ns != T0 + 4 * MIN]  # the 5th bar is missing
    outcomes = compute_outcomes(T0, bars, 60)
    assert horizon(outcomes, "+5m").result.value == pytest.approx(
        100.4 / 100.0 - 1
    )  # the 4th close


def test_daily_bars_cannot_answer_a_minute_but_can_answer_a_day() -> None:
    day = 86400
    bars = [bar(0, 100, 103, tf=day), bar(60 * 24, 103, 99, tf=day), bar(60 * 48, 99, 120, tf=day)]
    outcomes = compute_outcomes(T0, bars, day)
    for label in ("+1m", "+5m", "+15m", "+1h"):
        assert horizon(outcomes, label).result.reason is Reason.BARS_LONGER_THAN_HORIZON
    assert horizon(outcomes, "+1d").result.value == pytest.approx(0.03)
    assert outcomes.volume.ratio.reason is Reason.BARS_LONGER_THAN_HORIZON
    assert outcomes.volatility.ratio.reason is Reason.BARS_LONGER_THAN_HORIZON


def test_a_falling_price_is_a_negative_return() -> None:
    bars = [bar(i, 100 - i, 100 - i - 1) for i in range(10)]
    assert horizon(compute_outcomes(T0, bars, 60), "+5m").result.value == pytest.approx(-0.05)


def test_bars_before_the_event_never_change_a_return_or_an_excursion() -> None:
    after = ramp(10, 90, start_price=100.0)
    quiet = ramp(-60, 70, start_price=50.0)
    wild = ramp(-60, 70, start_price=500.0, step=3.0)
    a = compute_outcomes(T0 + 10 * MIN, [*quiet, *after], 60)
    b = compute_outcomes(T0 + 10 * MIN, [*wild, *after], 60)
    assert a.horizons == b.horizons and a.excursion == b.excursion and a.entry == b.entry


# ---- excursions ----------------------------------------------------------------------------


def test_the_excursions_are_the_highest_high_and_lowest_low_against_the_entry() -> None:
    bars = ramp(0, 10)
    bars[3] = bar(3, 100.3, 100.4, h=104.0, low=100.2)  # a spike up
    bars[6] = bar(6, 100.6, 100.7, h=100.8, low=97.0)  # a dip
    excursion = compute_outcomes(T0, bars, 60).excursion
    assert excursion is not None
    assert excursion.max_favorable.value == pytest.approx(0.04)
    assert excursion.max_adverse.value == pytest.approx(-0.03)
    assert excursion.bars == 10 and excursion.covered_seconds == 600
    assert not excursion.complete  # ten minutes of a 24-hour window


def test_a_window_the_bars_fully_cover_is_complete() -> None:
    excursion = compute_outcomes(T0, ramp(0, 24 * 60), 60).excursion
    assert excursion is not None and excursion.complete and excursion.covered_seconds == 86400


def test_a_window_one_bar_short_of_the_end_still_counts_as_covered_and_two_do_not() -> None:
    one_short = compute_outcomes(T0, ramp(0, 24 * 60 - 1), 60).excursion
    two_short = compute_outcomes(T0, ramp(0, 24 * 60 - 2), 60).excursion
    assert one_short is not None and one_short.complete
    assert two_short is not None and not two_short.complete


def test_a_price_that_never_falls_below_entry_has_an_adverse_excursion_of_zero_or_less() -> None:
    excursion = compute_outcomes(T0, ramp(0, 10), 60).excursion
    assert excursion is not None and excursion.max_adverse.value is not None
    assert excursion.max_adverse.value <= 0  # the entry bar's own low is its open


# ---- volume --------------------------------------------------------------------------------


def day_of_bars(volume_before: float, volume_after: float, hours_before: int = 24) -> list[B]:
    """One-minute bars: ``hours_before`` hours before minute 0 and two hours after it."""

    before = ramp(-60 * hours_before, 60 * hours_before, v=volume_before / 60)
    after = ramp(0, 120, v=volume_after / 60)
    return [*before, *after]


def test_volume_response_is_the_hour_after_over_the_median_of_the_hours_before() -> None:
    outcomes = compute_outcomes(T0, day_of_bars(600, 3000), 60)
    assert outcomes.volume.ratio.value == pytest.approx(5.0)
    assert outcomes.volume.event_value == pytest.approx(
        3000
    ) and outcomes.volume.baseline_value == pytest.approx(600)
    assert outcomes.volume.baseline_windows == 24


def test_the_median_ignores_one_unusual_hour() -> None:
    bars = day_of_bars(600, 1200)
    bars = [
        b
        if not (T0 - 3 * 60 * MIN <= b.bar_start_ns < T0 - 2 * 60 * MIN)
        else B(b.bar_start_ns, b.bar_end_ns, b.open, b.high, b.low, b.close, Decimal(1000))
        for b in bars
    ]
    assert compute_outcomes(T0, bars, 60).volume.ratio.value == pytest.approx(2.0)  # not the mean


def test_too_few_earlier_hours_is_no_baseline_not_a_ratio_to_nothing() -> None:
    outcomes = compute_outcomes(T0, day_of_bars(600, 3000, hours_before=2), 60)
    assert (
        outcomes.volume.ratio.reason is Reason.NO_BASELINE and outcomes.volume.baseline_windows == 2
    )
    assert outcomes.volume.event_value == pytest.approx(3000)


def test_earlier_hours_with_no_volume_are_a_zero_baseline() -> None:
    outcomes = compute_outcomes(T0, day_of_bars(0, 3000), 60)
    assert outcomes.volume.ratio.reason is Reason.ZERO_BASELINE


def test_hours_with_no_bars_at_all_are_not_counted_as_quiet_hours() -> None:
    # three earlier hours with bars, then a closed-market hole: the hole is not zero volume
    bars = [
        *ramp(-60 * 10, 60, v=10),
        *ramp(-60 * 9, 60, v=10),
        *ramp(-60 * 8, 60, v=10),
        *ramp(0, 120, v=20),
    ]
    outcomes = compute_outcomes(T0, bars, 60)
    assert outcomes.volume.baseline_windows == 3
    assert outcomes.volume.ratio.value == pytest.approx(2.0)


def test_the_baseline_is_the_hours_before_the_entry_not_before_the_event_was_known() -> None:
    friday = ramp(-60 * 24, 60 * 24, v=10)  # a full day of bars ending as the news is known
    monday = ramp(60 * 72, 120, v=20)  # the market reopens three days later
    outcomes = compute_outcomes(T0, [*friday, *monday], 60)
    assert outcomes.entry is not None and outcomes.entry.delay_seconds == 72 * 3600
    # the 24 hours before Monday's open are the closed weekend: nothing to compare with
    assert outcomes.volume.ratio.reason is Reason.NO_BASELINE
    assert outcomes.volume.baseline_windows == 0


def test_a_single_bar_in_the_hour_after_entry_has_volume_but_no_measurable_movement() -> None:
    bars = [*ramp(-60 * 5, 60 * 5), bar(0, 100, 101), bar(100, 100, 101)]
    outcomes = compute_outcomes(T0, bars, 60)
    assert outcomes.volume.event_value == pytest.approx(10)
    assert outcomes.volatility.ratio.reason is Reason.TOO_FEW_BARS


# ---- volatility ----------------------------------------------------------------------------


def zigzag(first: int, count: int, amplitude: float, v: float = 10) -> list[B]:
    out = []
    price = 100.0
    for i in range(count):
        nxt = price * (1 + amplitude * (1 if i % 2 == 0 else -1))
        out.append(bar(first + i, price, nxt, v=v))
        price = nxt
    return out


def test_volatility_response_is_the_movement_after_over_the_median_movement_before() -> None:
    bars = [*zigzag(-60 * 24, 60 * 24, 0.001), *zigzag(0, 120, 0.004)]
    outcomes = compute_outcomes(T0, bars, 60)
    assert outcomes.volatility.ratio.value == pytest.approx(4.0, rel=0.02)
    assert outcomes.volatility.baseline_windows == 24


def test_flat_earlier_hours_have_no_movement_to_compare_to() -> None:
    flat = [bar(i, 100, 100) for i in range(-60 * 5, 0)]
    outcomes = compute_outcomes(T0, [*flat, *zigzag(0, 120, 0.004)], 60)
    assert outcomes.volatility.ratio.reason is Reason.ZERO_BASELINE


def test_too_few_bars_after_entry_to_measure_movement() -> None:
    outcomes = compute_outcomes(T0, [*zigzag(-60 * 5, 60 * 5, 0.001), *zigzag(0, 5, 0.01)], 60)
    assert outcomes.volatility.ratio.reason is Reason.TOO_FEW_BARS
    assert outcomes.volatility.event_value is None
