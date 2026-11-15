"""Specification hash, registry rules and engine refusals (M6.2, M6.17-18, M6.29, M6.71-73)."""

from __future__ import annotations

import pytest

from tests.unit.indicators.test_kernels import candles
from trading_platform.indicators.engine import compute, resolve_spec
from trading_platform.indicators.kernels import (
    CompatibilityProfile,
    IndicatorParameterError,
    IndicatorSource,
    PointState,
)
from trading_platform.indicators.registry import (
    ALGORITHMS,
    BarColumns,
    ProfileNotSupportedError,
    UnsupportedSeriesError,
    find_algorithm,
    normalize_parameters,
)
from trading_platform.indicators.spec import IndicatorChartInstance, IndicatorSpec


def make_spec(indicator_id: str = "rsi", **overrides: object) -> IndicatorSpec:
    base: dict[str, object] = {
        "indicator_id": indicator_id,
        "algorithm_version": "1",
        "parameters": {},
        "source": None,
        "timeframe_seconds": 900,
        "session_policy": "REGULAR_ONLY",
        "adjustment_mode": "RAW",
    }
    base.update(overrides)
    return IndicatorSpec(**base)  # type: ignore[arg-type]


def columns(count: int = 200, *, volume: bool = True) -> BarColumns:
    high, low, close = candles(count, seed=5)
    return BarColumns(
        open=[c - 0.05 for c in close],
        high=high,
        low=low,
        close=close,
        volume=[abs(c) * 10 for c in close] if volume else None,
        anchors=[i // 26 for i in range(count)],
    )


# -- specification hash ---------------------------------------------------------------------------
def test_the_hash_is_stable_and_depends_on_every_mathematical_field() -> None:
    base = make_spec("rsi", parameters={"length": 14}, source=IndicatorSource.CLOSE)
    assert (
        base.spec_hash
        == make_spec("rsi", parameters={"length": 14}, source=IndicatorSource.CLOSE).spec_hash
    )
    assert len(base.spec_hash) == 64
    changed = [
        make_spec("rsi", parameters={"length": 15}, source=IndicatorSource.CLOSE),
        make_spec("rsi", parameters={"length": 14}, source=IndicatorSource.HL2),
        make_spec(
            "rsi", parameters={"length": 14}, source=IndicatorSource.CLOSE, timeframe_seconds=60
        ),
        make_spec(
            "rsi",
            parameters={"length": 14},
            source=IndicatorSource.CLOSE,
            session_policy="EXTENDED",
        ),
        make_spec(
            "rsi",
            parameters={"length": 14},
            source=IndicatorSource.CLOSE,
            adjustment_mode="SPLIT_ADJUSTED",
        ),
        make_spec(
            "rsi", parameters={"length": 14}, source=IndicatorSource.CLOSE, algorithm_version="2"
        ),
        make_spec(
            "rsi",
            parameters={"length": 14},
            source=IndicatorSource.CLOSE,
            compatibility_profile=CompatibilityProfile.TALIB_0_7_1,
        ),
    ]
    hashes = {spec.spec_hash for spec in changed} | {base.spec_hash}
    assert len(hashes) == len(changed) + 1


def test_parameter_order_does_not_change_the_hash_and_the_json_is_canonical() -> None:
    one = make_spec("macd", parameters={"fast": 12, "slow": 26, "signal": 9})
    two = make_spec("macd", parameters={"signal": 9, "slow": 26, "fast": 12})
    assert one.spec_hash == two.spec_hash
    assert one.canonical_json() == two.canonical_json()
    assert " " not in one.canonical_json()


def test_style_never_enters_the_hash_but_is_kept_per_instance() -> None:
    spec = make_spec("rsi")
    red = IndicatorChartInstance("a", spec, style={"color": "red", "levels": "30,70"})
    blue = IndicatorChartInstance("b", spec, style={"color": "blue"}, visible=False)
    assert (
        red.spec_hash == blue.spec_hash == spec.spec_hash
    )  # recolouring keeps cached results valid
    assert red.instance_id != blue.instance_id


def test_defaults_are_filled_so_rsi_and_rsi_14_are_the_same_spec() -> None:
    bare = resolve_spec(make_spec("rsi"))
    explicit = resolve_spec(
        make_spec("rsi", parameters={"length": 14}, source=IndicatorSource.CLOSE)
    )
    assert bare == explicit and bare.spec_hash == explicit.spec_hash
    assert bare.parameters == {"length": 14} and bare.source is IndicatorSource.CLOSE


# -- parameters -----------------------------------------------------------------------------------
def test_parameters_are_validated_never_coerced() -> None:
    rsi_definition = ALGORITHMS["rsi"]
    assert normalize_parameters(rsi_definition, {}) == {"length": 14}
    for bad in (
        {"length": "14"},
        {"length": 14.0},
        {"length": True},
        {"length": 0},
        {"length": 99999},
    ):
        with pytest.raises(IndicatorParameterError):
            normalize_parameters(rsi_definition, bad)
    with pytest.raises(IndicatorParameterError, match="unknown parameter"):
        normalize_parameters(rsi_definition, {"lenght": 14})
    bollinger = ALGORITHMS["bb"]
    assert normalize_parameters(bollinger, {"multiplier": 3})["multiplier"] == 3.0
    for bad in (
        {"multiplier": float("nan")},
        {"multiplier": -1},
        {"basis": "HMA"},
        {"multiplier": "2"},
    ):
        with pytest.raises(IndicatorParameterError):
            normalize_parameters(bollinger, bad)


def test_a_source_is_refused_for_indicators_that_have_none() -> None:
    with pytest.raises(IndicatorParameterError, match="price source"):
        resolve_spec(make_spec("atr", source=IndicatorSource.HL2))
    with pytest.raises(IndicatorParameterError, match="unknown indicator"):
        resolve_spec(make_spec("hma"))


def test_synonyms_are_aliases_of_one_algorithm() -> None:
    for name in ("rma", "SMMA", "Wilder MA", "wilder smoothing"):
        assert find_algorithm(name) is ALGORITHMS["rma"]
    assert find_algorithm("ADX") is ALGORITHMS["dmi"]
    assert find_algorithm("nonsense") is None


# -- warm-up table and lookback -------------------------------------------------------------------
@pytest.mark.parametrize("indicator_id", sorted(ALGORITHMS))
def test_the_declared_first_valid_index_matches_what_the_kernel_produces(indicator_id: str) -> None:
    """The M6.71 table is data in the registry; this proves it is TRUE for every output."""

    result = compute(make_spec(indicator_id), columns())
    definition = ALGORITHMS[indicator_id]
    declared = definition.first_valid(resolve_spec(make_spec(indicator_id)).parameters)
    for name, series in result.outputs.items():
        first = next(i for i, v in enumerate(series.values) if v is not None)
        assert first == declared[name], f"{indicator_id}.{name}"


def test_lookback_and_preroll_follow_the_indicator_kind() -> None:
    rsi_params = {"length": 14}
    macd_params = {"fast": 12, "slow": 26, "signal": 9}
    assert ALGORITHMS["rsi"].minimum_lookback(rsi_params) == 15
    assert ALGORITHMS["macd"].minimum_lookback(macd_params) == 34  # index 33 is the first signal
    assert ALGORITHMS["sma"].recommended_preroll({"length": 9}) == 8  # finite window: exact
    assert ALGORITHMS["ema"].recommended_preroll({"length": 9}) == 250  # max(5*8, 250)
    assert ALGORITHMS["ema"].recommended_preroll({"length": 200}) == 5 * 199  # max(5n, 250)
    assert ALGORITHMS["obv"].recommended_preroll({}) == 0  # cumulative: needs history/checkpoint
    assert ALGORITHMS["vwap"].recommended_preroll({"anchor": "SESSION"}) == 0
    assert ALGORITHMS["dmi"].minimum_lookback({"di_length": 14, "adx_smoothing": 14}) == 28


# -- engine ---------------------------------------------------------------------------------------
def test_the_result_carries_the_reproducibility_metadata() -> None:
    result = compute(make_spec("rsi"), columns())
    assert result.numeric_type == "float64" and result.engine_version == "1"
    assert result.algorithm_version == "1"
    assert result.compatibility_profile is CompatibilityProfile.PLATFORM_V1
    assert result.spec_hash == resolve_spec(make_spec("rsi")).spec_hash
    assert result.bar_count == 200
    points = result.outputs["value"]
    assert points.states[0] is PointState.WARMUP and points.values[0] is None  # never 0
    assert points.states[14] is PointState.VALID


def test_every_algorithm_runs_end_to_end_with_all_outputs() -> None:
    for indicator_id, definition in ALGORITHMS.items():
        result = compute(make_spec(indicator_id), columns())
        assert tuple(result.outputs) == definition.outputs
        assert all(len(s.values) == 200 == len(s.states) for s in result.outputs.values())


def test_a_source_changes_the_calculation() -> None:
    close = compute(make_spec("sma", source=IndicatorSource.CLOSE), columns()).outputs["value"]
    hl2 = compute(make_spec("sma", source=IndicatorSource.HL2), columns()).outputs["value"]
    assert close.values[50] != hl2.values[50]


def test_volume_indicators_refuse_a_series_without_volume_instead_of_using_one() -> None:
    for indicator_id in ("vwap", "obv", "vwma"):
        with pytest.raises(UnsupportedSeriesError):
            compute(make_spec(indicator_id), columns(volume=False))


def test_vwap_needs_session_anchors_from_m4_and_resets_on_them() -> None:
    no_anchors = columns()
    without = BarColumns(
        no_anchors.open, no_anchors.high, no_anchors.low, no_anchors.close, no_anchors.volume, None
    )
    with pytest.raises(UnsupportedSeriesError, match="anchor"):
        compute(make_spec("vwap"), without)
    result = compute(make_spec("vwap"), columns())
    typical = (columns().high[26] + columns().low[26] + columns().close[26]) / 3
    assert result.outputs["value"].values[26] == pytest.approx(typical)  # first bar of session 2


def test_unimplemented_profiles_are_refused_not_faked() -> None:
    with pytest.raises(ProfileNotSupportedError):
        compute(
            make_spec("rsi", compatibility_profile=CompatibilityProfile.TRADINGVIEW_V6_REFERENCE),
            columns(),
        )
    with pytest.raises(ProfileNotSupportedError):
        compute(make_spec("rsi", compatibility_profile=CompatibilityProfile.TALIB_0_7_1), columns())
    talib_obv = compute(
        make_spec("obv", compatibility_profile=CompatibilityProfile.TALIB_0_7_1), columns()
    )
    platform_obv = compute(make_spec("obv"), columns())
    assert talib_obv.outputs["value"].values[0] == columns().volume[0]  # type: ignore[index]
    assert platform_obv.outputs["value"].values[0] == 0.0


def test_invalid_parameters_and_versions_fail_loudly() -> None:
    with pytest.raises(IndicatorParameterError):
        compute(make_spec("macd", parameters={"fast": 26, "slow": 12}), columns())
    with pytest.raises(IndicatorParameterError, match="algorithm version"):
        compute(make_spec("rsi", algorithm_version="9"), columns())
    broken = BarColumns([1.0], [1.0, 2.0], [1.0], [1.0])
    with pytest.raises(IndicatorParameterError, match="differ in length"):
        compute(make_spec("sma"), broken)


def test_roc_and_vwap_keep_their_specific_states() -> None:
    flat_start = BarColumns(
        [0.0, 5.0, 6.0],
        [0.0, 5.0, 6.0],
        [0.0, 5.0, 6.0],
        [0.0, 5.0, 6.0],
        [1.0, 1.0, 1.0],
        [0, 0, 0],
    )
    roc_result = compute(make_spec("roc", parameters={"length": 1}), flat_start)
    assert roc_result.outputs["value"].states[1] is PointState.INVALID_INPUT_DENOMINATOR
    no_volume_yet = BarColumns([1.0, 2.0], [1.0, 2.0], [1.0, 2.0], [1.0, 2.0], [0.0, 3.0], [0, 0])
    vwap_result = compute(make_spec("vwap"), no_volume_yet)
    assert vwap_result.outputs["value"].states == [PointState.UNAVAILABLE_VOLUME, PointState.VALID]
