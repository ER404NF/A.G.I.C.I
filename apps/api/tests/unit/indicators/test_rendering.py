"""Rendering metadata is backend data, complete and consistent (M6.154-M6.166, M6.186-M6.187)."""

from __future__ import annotations

from trading_platform.indicators.registry import ALGORITHMS
from trading_platform.indicators.rendering import (
    RENDERING,
    PanePolicy,
    PlotType,
    ScalePolicy,
    rendering_for,
)


def test_every_algorithm_has_rendering_metadata_and_plots_only_real_outputs() -> None:
    assert set(RENDERING) == set(ALGORITHMS)
    for indicator_id, spec in RENDERING.items():
        assert spec.plots, indicator_id
        assert {p.output_key for p in spec.plots} <= set(ALGORITHMS[indicator_id].outputs)


def test_the_pane_policy_matches_the_spec_table() -> None:
    overlays = {"sma", "ema", "wma", "rma", "bb", "vwap", "vwma"}
    for indicator_id in ALGORITHMS:
        expected = PanePolicy.PRICE_OVERLAY if indicator_id in overlays else PanePolicy.SEPARATE
        assert rendering_for(indicator_id).pane_policy is expected, indicator_id


def test_overlays_share_the_price_scale_and_oscillators_are_bounded() -> None:
    for indicator_id in ("sma", "ema", "bb", "vwap"):
        assert {p.scale_policy for p in rendering_for(indicator_id).plots} == {ScalePolicy.PRICE}
    for indicator_id in ("rsi", "stoch", "dmi"):
        assert {p.scale_policy for p in rendering_for(indicator_id).plots} == {
            ScalePolicy.BOUNDED_0_100
        }
    assert rendering_for("atr").plots[0].scale_policy is ScalePolicy.AUTOSCALE_NONNEGATIVE
    assert rendering_for("obv").plots[0].scale_policy is ScalePolicy.AUTOSCALE


def test_reference_lines_are_visual_defaults_not_thresholds_of_truth() -> None:
    assert rendering_for("rsi").reference_lines == (30.0, 70.0)
    assert rendering_for("stoch").reference_lines == (20.0, 80.0)
    assert rendering_for("macd").reference_lines == (0.0,)
    assert rendering_for("roc").reference_lines == (0.0,)
    assert rendering_for("dmi").reference_lines == ()  # 25 is optional, never a default truth
    assert 25.0 in rendering_for("dmi").optional_reference_lines


def test_macd_draws_a_histogram_and_two_lines_and_stochastic_hides_the_raw_fastk() -> None:
    macd = {p.output_key: p.plot_type for p in rendering_for("macd").plots}
    assert macd == {
        "histogram": PlotType.HISTOGRAM,
        "macd": PlotType.LINE,
        "signal": PlotType.LINE,
    }
    assert [p.output_key for p in rendering_for("stoch").plots] == ["k", "d"]
