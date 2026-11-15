"""Batch/live parity, revisions, recompute plans and quality states (M6.12-16, M6.77-86)."""

from __future__ import annotations

import random
from dataclasses import replace
from decimal import Decimal

import pytest

from tests.unit.marketdata.test_canonical_models import MIN, T0, make_bar
from trading_platform.indicators.bars import (
    bar_flags,
    columns_from_market_bars,
    utc_day_anchors,
)
from trading_platform.indicators.incremental import (
    IncrementalIndicator,
    RecomputeKind,
    ReconcileRequiredError,
    UpdateOutcome,
)
from trading_platform.indicators.quality import IndicatorPointState
from trading_platform.indicators.registry import ALGORITHMS
from trading_platform.indicators.spec import IndicatorSpec
from trading_platform.marketdata.enums import AdjustmentMode, BarSettlementState
from trading_platform.marketdata.models import MarketBar

SESSION_BARS = 50  # bars per synthetic session (the VWAP anchor)


def spec_for(indicator_id: str) -> IndicatorSpec:
    return IndicatorSpec(indicator_id, "1", {}, None, 60, "ALL_PROVIDER", "RAW")


def anchors_by_session(bars: list[MarketBar]) -> list[int]:
    return [(b.bar_start_ns - T0) // (SESSION_BARS * MIN) for b in bars]


def market_bars(count: int, seed: int = 3, **overrides: object) -> list[MarketBar]:
    rng = random.Random(seed)
    price = 100.0
    bars: list[MarketBar] = []
    for i in range(count):
        opened = price
        price = max(1.0, price + rng.uniform(-1.5, 1.5))
        bars.append(
            make_bar(
                T0 + i * MIN,
                open=Decimal(str(round(opened, 4))),
                high=Decimal(str(round(max(opened, price) + rng.uniform(0.05, 0.6), 4))),
                low=Decimal(str(round(min(opened, price) - rng.uniform(0.05, 0.6), 4))),
                close=Decimal(str(round(price, 4))),
                volume=Decimal(str(rng.randint(100, 5000))),
                **overrides,
            )
        )
    return bars


def bump(bar: MarketBar, amount: int, revision: int) -> MarketBar:
    """The same bar with a higher close (and high, so the OHLC invariant holds)."""

    return replace(
        bar,
        revision=revision,
        close=bar.close + amount,
        high=bar.high + amount,
    )


def assert_same(left: dict, right: dict, tolerance: float = 1e-9) -> None:  # type: ignore[type-arg]
    assert left.keys() == right.keys()
    for name in left:
        assert left[name].states == right[name].states, name
        for a, b in zip(left[name].values, right[name].values, strict=True):
            if a is None or b is None:
                assert a is b, name
            else:
                assert a == pytest.approx(b, rel=tolerance, abs=tolerance), name


def batch(indicator_id: str, bars: list[MarketBar]) -> dict:  # type: ignore[type-arg]
    indicator = IncrementalIndicator(spec_for(indicator_id), anchors=anchors_by_session)
    indicator.seed(bars)
    return indicator.snapshot()


# -- batch / live parity (M6.83) ------------------------------------------------------------------
@pytest.mark.parametrize("indicator_id", sorted(ALGORITHMS))
def test_appending_bar_by_bar_equals_the_batch_calculation(indicator_id: str) -> None:
    bars = market_bars(180)
    live = IncrementalIndicator(spec_for(indicator_id), anchors=anchors_by_session)
    live.seed(bars[:40])
    for bar in bars[40:]:
        live.append(bar)
    assert live.bar_count == 180
    assert_same(live.snapshot(), batch(indicator_id, bars))


@pytest.mark.parametrize("indicator_id", sorted(ALGORITHMS))
def test_revising_a_bar_equals_recalculating_the_revised_history(indicator_id: str) -> None:
    bars = market_bars(180)
    live = IncrementalIndicator(spec_for(indicator_id), anchors=anchors_by_session)
    live.seed(bars)
    j = 100
    revised = replace(
        bars[j],
        revision=2,
        close=bars[j].close + Decimal("1.5"),
        high=bars[j].high + Decimal("1.5"),
    )
    plan = live.revise(revised)
    assert plan.outcome is UpdateOutcome.APPLIED and plan.from_index == j
    assert_same(live.snapshot(), batch(indicator_id, [*bars[:j], revised, *bars[j + 1 :]]))


def test_the_last_live_bar_revised_many_times_is_a_revise_never_an_append() -> None:
    bars = market_bars(120)
    live = IncrementalIndicator(spec_for("rsi"))
    live.seed(bars[:-1])
    live.append(bars[-1])
    for revision in range(2, 6):
        forming = replace(
            bars[-1],
            revision=revision,
            close=bars[-1].close + Decimal(revision),
            high=bars[-1].high + Decimal(revision),
        )
        live.revise(forming)
    assert live.bar_count == 120
    assert_same(live.snapshot(), batch("rsi", [*bars[:-1], forming]))


def test_stale_and_unknown_revisions_and_out_of_order_appends() -> None:
    bars = market_bars(60)
    live = IncrementalIndicator(spec_for("sma"))
    live.seed(bars)
    stale = live.revise(bump(bars[30], 5, 1))
    assert stale.outcome is UpdateOutcome.IGNORED_STALE  # not newer than what is applied
    with pytest.raises(ReconcileRequiredError):
        live.revise(make_bar(T0 - 10 * MIN, revision=2))  # a bar the indicator never had
    with pytest.raises(ValueError, match="later bar"):
        live.append(bars[10])
    assert_same(live.snapshot(), batch("sma", bars))  # nothing changed


# -- recompute plans (M6.78-M6.81) ----------------------------------------------------------------
def test_recompute_plans_follow_the_dependence_class() -> None:
    bars = market_bars(180)
    plans = {}
    for indicator_id in ("sma", "rsi", "vwap", "obv"):
        live = IncrementalIndicator(spec_for(indicator_id), anchors=anchors_by_session)
        live.seed(bars)
        plans[indicator_id] = live.revise(bump(bars[120], 1, 2))
    assert (
        plans["sma"].kind is RecomputeKind.FINITE_SUFFIX and plans["sma"].slice_start == 120 - 9 + 1
    )
    assert plans["rsi"].kind is RecomputeKind.FULL_HISTORY and plans["rsi"].slice_start == 0
    assert (
        plans["vwap"].kind is RecomputeKind.ANCHOR and plans["vwap"].slice_start == 100
    )  # session start
    assert plans["obv"].kind is RecomputeKind.FULL_HISTORY  # cumulative from the beginning


# -- quality states (M6.12-M6.16) -----------------------------------------------------------------
def test_warmup_points_have_no_value_and_valid_points_follow() -> None:
    live = IncrementalIndicator(spec_for("rsi"))
    live.seed(market_bars(30))
    points = live.points()
    assert points[0].state is IndicatorPointState.WARMUP and points[0].values["value"] is None
    assert points[14].state is IndicatorPointState.VALID and points[14].values["value"] is not None
    assert all(p.input_revision == 1 for p in points)


def test_a_provisional_bar_marks_only_the_points_that_depend_on_it() -> None:
    bars = market_bars(40)
    bars[30] = replace(bars[30], settlement_state=BarSettlementState.PROVISIONAL)
    live = IncrementalIndicator(spec_for("sma"))  # SMA(9): points 30..38 contain bar 30
    live.seed(bars)
    points = live.points()
    assert points[29].state is IndicatorPointState.VALID  # earlier windows never saw the bar
    assert (
        points[30].state is IndicatorPointState.PROVISIONAL and points[30].contains_provisional_bar
    )
    assert points[38].state is IndicatorPointState.PROVISIONAL
    assert points[39].state is IndicatorPointState.VALID  # its window (31..39) no longer has it
    assert not points[39].contains_provisional_bar


def test_a_revised_after_settlement_bar_is_marked_revised() -> None:
    bars = market_bars(30)
    bars[15] = replace(bars[15], settlement_state=BarSettlementState.REVISED_AFTER_SETTLEMENT)
    live = IncrementalIndicator(spec_for("sma"))
    live.seed(bars)
    states = [p.state for p in live.points()]
    assert states[15] is IndicatorPointState.REVISED and states[23] is IndicatorPointState.REVISED
    assert states[24] is IndicatorPointState.VALID and states[14] is IndicatorPointState.VALID


def test_a_known_source_gap_taints_the_values_computed_across_it() -> None:
    bars = market_bars(40)
    # bars 19 -> 20 have a hole recorded by M4 between them; the engine does NOT fill it
    gap = (bars[19].bar_end_ns, bars[20].bar_start_ns)
    del bars[20:21]  # the missing bar (start T0 + 20 min) is simply absent from the sequence
    gap = (T0 + 20 * MIN, T0 + 21 * MIN)
    live = IncrementalIndicator(spec_for("sma"), gaps=[gap])
    live.seed(bars)
    states = [p.state for p in live.points()]
    assert live.bar_count == 39  # nothing was inserted
    tainted = [i for i, s in enumerate(states) if s is IndicatorPointState.TAINTED_INPUT_GAP]
    assert tainted == list(range(20, 28))  # the eight windows (n=9) that span the hole
    assert states[19] is IndicatorPointState.VALID and states[28] is IndicatorPointState.VALID


def test_expected_closures_are_not_gaps_only_recorded_gaps_are() -> None:
    bars = market_bars(30)
    weekend = [
        replace(
            b,
            bar_start_ns=b.bar_start_ns + 3 * 86_400_000_000_000,
            bar_end_ns=b.bar_end_ns + 3 * 86_400_000_000_000,
        )
        for b in bars[15:]
    ]
    joined = [*bars[:15], *weekend]
    assert not any(f.gap_before for f in bar_flags(joined))  # no gap record: no taint


def test_recursive_indicators_only_carry_a_gap_for_the_convergence_horizon() -> None:
    bars = market_bars(600)
    del bars[10]  # a missing bar; M4 recorded the hole [T0+10min, T0+11min)
    live = IncrementalIndicator(spec_for("rsi"), gaps=[(T0 + 10 * MIN, T0 + 11 * MIN)])
    live.seed(bars)
    states = [p.state for p in live.points()]
    assert states[100] is IndicatorPointState.TAINTED_INPUT_GAP
    assert states[550] is IndicatorPointState.VALID  # the gap decayed out of the value


def test_undefined_inputs_are_unavailable_not_zero() -> None:
    bars = market_bars(10)
    bars[0] = replace(
        bars[0], open=Decimal("0"), high=Decimal("0.0001"), low=Decimal("0"), close=Decimal("0")
    )
    live = IncrementalIndicator(spec_for("roc"))
    live.seed(bars)
    point = live.points()[9]  # ROC(9) at index 9 divides by bar 0's close of 0
    assert point.state is IndicatorPointState.UNAVAILABLE and point.values["value"] is None


# -- the M4 boundary ------------------------------------------------------------------------------
def test_decimal_to_float64_conversion_is_explicit_and_leaves_the_bars_untouched() -> None:
    bars = market_bars(3)
    before = [b.close for b in bars]
    columns = columns_from_market_bars(bars)
    assert columns.close == [float(c) for c in before] and [b.close for b in bars] == before
    assert isinstance(columns.close[0], float)


def test_a_series_without_volume_has_no_volume_column() -> None:
    columns = columns_from_market_bars(market_bars(3), has_volume=False)
    assert columns.volume is None


def test_mixed_lineages_and_unordered_bars_are_refused() -> None:
    bars = market_bars(5)
    with pytest.raises(ValueError, match="mixes"):
        columns_from_market_bars([*bars[:2], replace(bars[2], feed_id="sip")])
    with pytest.raises(ValueError, match="mixes adjustment"):
        columns_from_market_bars(
            [*bars[:2], replace(bars[2], adjustment_mode=AdjustmentMode.SPLIT_ADJUSTED)]
        )
    with pytest.raises(ValueError, match="strictly increasing"):
        columns_from_market_bars([bars[1], bars[0]])


def test_utc_day_anchors_group_bars_by_utc_day() -> None:
    bars = market_bars(3)
    day = 86_400_000_000_000
    later = replace(
        bars[2],
        bar_start_ns=bars[2].bar_start_ns + 2 * day,
        bar_end_ns=bars[2].bar_end_ns + 2 * day,
    )
    anchors = utc_day_anchors([bars[0], bars[1], later])
    assert anchors[0] == anchors[1] and anchors[2] == anchors[1] + 2
