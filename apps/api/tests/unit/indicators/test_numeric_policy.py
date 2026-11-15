"""Numerical policy and edge cases from M6.117-M6.126, M6.148: constant and monotonic series,
very small and very large prices, gaps, exact source transformations, non-finite input."""

from __future__ import annotations

import math
from fractions import Fraction

import pytest

from trading_platform.indicators.engine import compute
from trading_platform.indicators.kernels import (
    IndicatorParameterError,
    IndicatorSource,
    atr,
    bollinger,
    ema,
    obv,
    price_source,
    rma,
    roc,
    rsi,
    sma,
    stochastic,
    true_range,
    wma,
)
from trading_platform.indicators.registry import BarColumns
from trading_platform.indicators.spec import IndicatorSpec

STRICT = {"rel": 1e-10, "abs": 1e-10}  # M6.148: strict, never loosened to make a test pass


def series_of(values: list[float], spread: float = 0.5) -> BarColumns:
    return BarColumns(
        open=values,
        high=[v + spread for v in values],
        low=[v - spread for v in values],
        close=values,
        volume=[100.0] * len(values),
        anchors=[0] * len(values),
    )


def spec(indicator_id: str) -> IndicatorSpec:
    return IndicatorSpec(indicator_id, "1", {}, None, 60, "ALL_PROVIDER", "RAW")


# -- constant series (M6.122) ---------------------------------------------------------------------
def test_a_constant_series_gives_the_defined_answer_for_every_indicator() -> None:
    price = 42.5
    flat = [price] * 60
    for kernel in (sma, ema, wma, rma):
        valid = [v for v in kernel(flat, 9) if v is not None]
        assert valid == [pytest.approx(price, **STRICT)] * 52
    bands = bollinger(flat, 20, 2.0)
    assert bands.upper[30] == bands.basis[30] == bands.lower[30] == pytest.approx(price)
    assert [v for v in atr(flat, flat, flat, 14) if v is not None] == [0.0] * 46  # no gaps
    assert stochastic(flat, flat, flat, 14, 3, 3).k[20] == 0.0  # the PLATFORM_V1 flat-range rule
    assert [v for v in roc(flat, 9).values if v is not None] == [0.0] * 51
    assert [v for v in rsi(flat, 14) if v is not None] == [0.0] * 46  # the PLATFORM_V1 flat rule
    assert set(obv(flat, [10.0] * 60)) == {0.0}  # unchanged after the seed


# -- monotonic series (M6.123-M6.124) -------------------------------------------------------------
def test_a_rising_series_has_rsi_100_positive_roc_and_a_nondecreasing_obv() -> None:
    rising = [float(i + 1) for i in range(60)]
    assert [v for v in rsi(rising, 14) if v is not None] == [100.0] * 46
    assert all(v > 0 for v in roc(rising, 9).values if v is not None)
    line = obv(rising, [7.0] * 60)
    assert all(later >= earlier for earlier, later in zip(line, line[1:], strict=False))


def test_a_falling_series_has_rsi_0_negative_roc_and_a_decreasing_obv() -> None:
    falling = [float(100 - i) for i in range(60)]
    assert [v for v in rsi(falling, 14) if v is not None] == [0.0] * 46
    assert all(v < 0 for v in roc(falling, 9).values if v is not None)
    line = obv(falling, [7.0] * 60)
    assert all(later < earlier for earlier, later in zip(line, line[1:], strict=False))


# -- small and large prices (M6.120-M6.121) -------------------------------------------------------
@pytest.mark.parametrize("scale", [1e-8, 1e-6])
def test_tiny_prices_are_not_rounded_to_no_movement(scale: float) -> None:
    shape = [1 + 0.1 * ((i * 7) % 5) for i in range(60)]
    tiny = rsi([scale * v for v in shape], 14)
    reference = rsi(shape, 14)  # the same movements at a normal scale
    for got, want in zip(tiny, reference, strict=True):
        if want is None:
            assert got is None
        else:
            assert got == pytest.approx(want, abs=1e-7)  # scale invariance: nothing was zeroed
    assert any(v not in (0.0, 100.0) for v in tiny if v is not None)
    small_bands = bollinger([scale * v for v in shape], 20, 2.0)
    assert small_bands.upper[30] > small_bands.basis[30] > small_bands.lower[30]  # spread kept


@pytest.mark.parametrize("level", [1e6, 1e9])
def test_large_prices_with_a_small_spread_do_not_cancel_the_variance(level: float) -> None:
    deltas = (0.5, -0.5, 0.25, -0.25, 0.75, -0.75, 0.1, -0.1) * 3
    window = [level + delta for delta in deltas]
    bands = bollinger(window, 20, 2.0)
    mean = math.fsum(window[-20:]) / 20
    sigma = math.sqrt(math.fsum((x - mean) ** 2 for x in window[-20:]) / 20)
    assert sigma > 0  # not cancelled to zero
    assert bands.upper[-1] - bands.basis[-1] == pytest.approx(2 * sigma, rel=1e-6)
    assert sma(window, 20)[-1] == pytest.approx(mean, rel=1e-13)


# -- true range across a gap (M6.125) -------------------------------------------------------------
def test_true_range_and_atr_capture_an_overnight_gap() -> None:
    high = [101.0, 102.0, 111.0, 112.0]
    low = [99.0, 100.0, 109.0, 110.0]
    close = [100.0, 101.0, 110.0, 111.0]
    tr = true_range(high, low, close)
    assert tr[1] == 2.0  # a normal bar
    assert tr[2] == 10.0  # high - previous close: the gap up, NOT high - low (= 2)
    assert atr(high, low, close, 2)[2] == pytest.approx((2.0 + 10.0) / 2)


# -- exact source transformations (M6.126) --------------------------------------------------------
def test_price_sources_match_exact_rational_arithmetic() -> None:
    o, h, lo, c = [10.0], [14.0], [8.0], [12.0]
    assert price_source(IndicatorSource.HL2, o, h, lo, c) == [11.0]
    assert price_source(IndicatorSource.OHLC4, o, h, lo, c) == [11.0]
    hlc3 = price_source(IndicatorSource.HLC3, o, h, lo, c)[0]
    assert hlc3 == pytest.approx(float(Fraction(34, 3)), rel=1e-15)


# -- NaN / infinity policy (M6.117) ---------------------------------------------------------------
@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_a_non_finite_input_is_a_calculation_error_not_a_value(bad: float) -> None:
    values = [10.0] * 30
    values[10] = bad
    with pytest.raises(IndicatorParameterError, match="NaN or infinite"):
        compute(spec("sma"), series_of(values))
    clean = series_of([10.0] * 30)
    broken = BarColumns(
        clean.open, clean.high, clean.low, clean.close, [100.0] * 29 + [bad], clean.anchors
    )
    with pytest.raises(IndicatorParameterError, match="volume"):
        compute(spec("obv"), broken)


def test_no_epsilon_replaces_a_zero_denominator() -> None:
    # ROC over a zero base is undefined, not x / 1e-12: no value and an explicit state
    assert roc([0.0, 3.0], 1).values == [None, None]
