"""Indicator kernels against hand-computed values and independent reference implementations
(M6.20-M6.70). No TA-Lib and no NumPy are available here, so the "oracles" are (a) small worked
examples computed by hand and (b) straightforward brute-force re-implementations written
differently from the kernels. External TA-Lib / TradingView parity is NOT yet verified."""

from __future__ import annotations

import math
import random

import pytest

from trading_platform.indicators.kernels import (
    REBASE_INTERVAL,
    CompatibilityProfile,
    IndicatorParameterError,
    IndicatorSource,
    PointState,
    atr,
    bollinger,
    dmi_adx,
    ema,
    macd,
    natr,
    obv,
    price_source,
    rma,
    roc,
    rsi,
    sma,
    stochastic,
    true_range,
    vwap,
    vwma,
    wma,
)

APPROX = {"rel": 1e-12, "abs": 1e-12}


def walk(count: int, seed: int = 7, start: float = 100.0) -> list[float]:
    rng = random.Random(seed)
    values = [start]
    for _ in range(count - 1):
        values.append(max(1.0, values[-1] + rng.uniform(-2, 2)))
    return values


def candles(count: int, seed: int = 11) -> tuple[list[float], list[float], list[float]]:
    rng = random.Random(seed)
    close = walk(count, seed)
    high = [c + rng.uniform(0.1, 1.5) for c in close]
    low = [c - rng.uniform(0.1, 1.5) for c in close]
    return high, low, close


def first_valid(series: list[float | None]) -> int:
    return next(i for i, v in enumerate(series) if v is not None)


# -- moving averages ------------------------------------------------------------------------------
def test_sma_matches_the_definition_and_starts_at_n_minus_1() -> None:
    data = walk(60)
    result = sma(data, 9)
    assert first_valid(result) == 8
    for t in range(8, 60):
        assert result[t] == pytest.approx(sum(data[t - 8 : t + 1]) / 9, **APPROX)


def test_sma_rebase_keeps_a_long_series_exact() -> None:
    data = walk(REBASE_INTERVAL * 2 + 100, seed=3, start=1e6)
    result = sma(data, 20)
    last = len(data) - 1
    assert result[last] == pytest.approx(math.fsum(data[last - 19 : last + 1]) / 20, rel=1e-13)


def test_ema_is_seeded_with_the_sma_then_recurses() -> None:
    result = ema([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], 3)
    assert result[:2] == [None, None]
    assert result[2] == 2.0  # SMA of the first three
    assert result[3:] == [3.0, 4.0, 5.0]  # alpha 0.5: 0.5*4+0.5*2, ...


def test_wma_weights_oldest_1_to_newest_n() -> None:
    result = wma([1.0, 2.0, 3.0, 4.0], 3)
    assert result[2] == pytest.approx((1 * 1 + 2 * 2 + 3 * 3) / 6)
    assert result[3] == pytest.approx((1 * 2 + 2 * 3 + 3 * 4) / 6)


def test_wma_incremental_recurrence_equals_the_direct_dot_product() -> None:
    data = walk(200)
    n = 14
    result = wma(data, n)
    for t in range(n - 1, 200):
        direct = sum((k + 1) * data[t - n + 1 + k] for k in range(n)) / (n * (n + 1) / 2)
        assert result[t] == pytest.approx(direct, rel=1e-11)


def test_rma_is_wilder_smoothing() -> None:
    result = rma([3.0, 3.0, 3.0, 6.0, 9.0], 3)
    assert result[2] == 3.0
    assert result[3] == pytest.approx((2 * 3.0 + 6.0) / 3)
    assert result[4] == pytest.approx((2 * result[3] + 9.0) / 3)  # type: ignore[operator]


def test_vwma_weights_by_volume_and_needs_volume() -> None:
    result = vwma([10.0, 20.0, 30.0], [1.0, 1.0, 2.0], 2)
    assert result[1] == pytest.approx((10 * 1 + 20 * 1) / 2)
    assert result[2] == pytest.approx((20 * 1 + 30 * 2) / 3)
    assert vwma([1.0, 2.0], [0.0, 0.0], 2) == [None, None]  # never volume=1 in its place


@pytest.mark.parametrize("kernel", [sma, ema, wma, rma])
def test_short_input_has_only_warmup_and_bad_periods_are_rejected(kernel) -> None:  # type: ignore[no-untyped-def]
    assert kernel([1.0, 2.0], 5) == [None, None]
    assert kernel([], 3) == []
    for bad in (0, -1):
        with pytest.raises(IndicatorParameterError):
            kernel([1.0, 2.0, 3.0], bad)


# -- RSI ------------------------------------------------------------------------------------------
def reference_rsi(data: list[float], n: int) -> list[float | None]:
    """The textbook long form: RS = average gain / average loss, 100 - 100/(1+RS)."""

    out: list[float | None] = [None] * len(data)
    gains = [max(data[i] - data[i - 1], 0) for i in range(1, len(data))]
    losses = [max(data[i - 1] - data[i], 0) for i in range(1, len(data))]
    avg_g, avg_l = sum(gains[:n]) / n, sum(losses[:n]) / n
    for i in range(n, len(data)):
        if i > n:
            avg_g = (avg_g * (n - 1) + gains[i - 1]) / n
            avg_l = (avg_l * (n - 1) + losses[i - 1]) / n
        out[i] = 100.0 if avg_l == 0 else 100 - 100 / (1 + avg_g / avg_l)
    return out


def test_rsi_matches_the_long_form_and_starts_at_index_n() -> None:
    data = walk(120)
    result = rsi(data, 14)
    expected = reference_rsi(data, 14)
    assert first_valid(result) == 14
    for got, want in zip(result, expected, strict=True):
        if want is None:
            assert got is None
        else:
            assert got == pytest.approx(want, abs=1e-9)


def test_rsi_edge_cases_are_locked() -> None:
    n = 5
    assert rsi([10.0] * 12, n)[n:] == [0.0] * 7  # flat: both zero -> 0
    assert rsi([float(i) for i in range(12)], n)[n:] == [100.0] * 7  # only gains -> 100
    assert rsi([float(20 - i) for i in range(12)], n)[n:] == [0.0] * 7  # only losses -> 0


def test_rsi_stays_within_0_and_100() -> None:
    assert all(0.0 <= v <= 100.0 for v in rsi(walk(500, seed=5), 14) if v is not None)


# -- MACD -----------------------------------------------------------------------------------------
def test_macd_indices_and_algebra() -> None:
    data = walk(120)
    result = macd(data, 12, 26, 9)
    assert first_valid(result.macd) == 25  # slow - 1
    assert first_valid(result.signal) == 33  # slow + signal - 2
    assert first_valid(result.histogram) == 33
    fast_line, slow_line = ema(data, 12), ema(data, 26)
    for t in range(25, 120):
        assert result.macd[t] == pytest.approx(fast_line[t] - slow_line[t], **APPROX)  # type: ignore[operator]
    for t in range(33, 120):
        assert result.histogram[t] == pytest.approx(result.macd[t] - result.signal[t], **APPROX)  # type: ignore[operator]


def test_macd_rejects_bad_parameters_instead_of_swapping() -> None:
    for fast, slow, signal in [(26, 12, 9), (12, 12, 9), (0, 26, 9), (12, 1, 9), (12, 26, 0)]:
        with pytest.raises(IndicatorParameterError):
            macd([1.0] * 100, fast, slow, signal)


# -- Bollinger ------------------------------------------------------------------------------------
def test_bollinger_uses_the_population_standard_deviation() -> None:
    # the classic example: mean 5, population sigma exactly 2 (sample sigma would be ~2.14)
    window = [2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0]
    result = bollinger(window, 8, 2.0)
    assert result.basis[7] == 5.0
    assert result.upper[7] == pytest.approx(9.0)
    assert result.lower[7] == pytest.approx(1.0)


def test_bollinger_deviation_stays_on_the_raw_window_for_other_bases() -> None:
    data = walk(60)
    n = 20
    result = bollinger(data, n, 2.0, basis="EMA")
    t = 40
    window = data[t - n + 1 : t + 1]
    mean = sum(window) / n
    sigma = math.sqrt(sum((x - mean) ** 2 for x in window) / n)  # around the RAW mean, not the EMA
    assert result.upper[t] == pytest.approx(result.basis[t] + 2 * sigma, **APPROX)  # type: ignore[operator]


def test_bollinger_flat_series_has_zero_width_and_bad_arguments_fail() -> None:
    flat = bollinger([5.0] * 30, 20, 2.0)
    assert flat.upper[25] == flat.basis[25] == flat.lower[25] == 5.0
    with pytest.raises(IndicatorParameterError):
        bollinger([1.0] * 30, 20, -1.0)
    with pytest.raises(IndicatorParameterError):
        bollinger([1.0] * 30, 20, 2.0, basis="HMA")


# -- ATR / true range -----------------------------------------------------------------------------
def test_true_range_has_no_first_bar_and_captures_gaps() -> None:
    high = [10.0, 11.0, 13.0]
    low = [8.0, 9.0, 12.0]
    close = [9.0, 10.0, 12.5]
    tr = true_range(high, low, close)
    assert tr[0] is None
    assert tr[1] == 2.0  # max(2, |11-9|, |9-9|)
    assert tr[2] == 3.0  # the gap up from a 10.0 close: |13-10|


def test_atr_seed_and_wilder_recurrence() -> None:
    high = [10.0, 11.0, 12.0, 13.0]
    low = [8.0, 9.0, 10.0, 12.0]
    close = [9.0, 10.0, 11.0, 12.5]
    result = atr(high, low, close, 2)
    assert result[:2] == [None, None]
    assert result[2] == pytest.approx((2.0 + 2.0) / 2)  # mean of TR 1..2
    tr3 = max(1.0, abs(13 - 11), abs(12 - 11))
    assert result[3] == pytest.approx((1 * 2.0 + tr3) / 2)


def test_natr_is_atr_as_a_percentage_of_close() -> None:
    high, low, close = candles(50)
    average, normalized = atr(high, low, close, 14), natr(high, low, close, 14)
    assert normalized[14] == pytest.approx(100 * average[14] / close[14])  # type: ignore[operator]
    assert natr([1.0, 2.0, 3.0], [1.0, 1.0, 1.0], [0.0, 0.0, 0.0], 1)[1:] == [None, None]


# -- stochastic -----------------------------------------------------------------------------------
def test_stochastic_values_and_warmup_indices() -> None:
    high, low, close = candles(80)
    result = stochastic(high, low, close, 14, 3, 3)
    assert first_valid(result.fast_k) == 13
    assert first_valid(result.k) == 15
    assert first_valid(result.d) == 17
    t = 30
    hh, ll = max(high[t - 13 : t + 1]), min(low[t - 13 : t + 1])
    assert result.fast_k[t] == pytest.approx(100 * (close[t] - ll) / (hh - ll), **APPROX)  # type: ignore[operator]
    assert result.k[t] == pytest.approx(sum(result.fast_k[t - 2 : t + 1]) / 3, **APPROX)  # type: ignore[arg-type]


def test_stochastic_flat_range_is_zero_not_nan() -> None:
    flat = [5.0] * 20
    result = stochastic(flat, flat, flat, 5, 1, 1)
    assert result.fast_k[4:] == [0.0] * 16
    assert all(v is None or math.isfinite(v) for v in result.d)


# -- ADX / DMI ------------------------------------------------------------------------------------
def reference_dmi(high, low, close, n, m):  # type: ignore[no-untyped-def]
    """Wilder's original sum-form smoothing (new = old - old/n + current): a differently written
    route to the same DI and ADX."""

    size = len(close)
    tr = [
        max(high[t] - low[t], abs(high[t] - close[t - 1]), abs(low[t] - close[t - 1]))
        for t in range(1, size)
    ]
    pdm, mdm = [], []
    for t in range(1, size):
        up, down = high[t] - high[t - 1], low[t - 1] - low[t]
        pdm.append(up if up > down and up > 0 else 0.0)
        mdm.append(down if down > up and down > 0 else 0.0)
    s_tr, s_p, s_m = sum(tr[:n]), sum(pdm[:n]), sum(mdm[:n])
    dxs, plus_out, minus_out = [], {}, {}
    for i in range(n - 1, len(tr)):
        if i > n - 1:
            s_tr = s_tr - s_tr / n + tr[i]
            s_p = s_p - s_p / n + pdm[i]
            s_m = s_m - s_m / n + mdm[i]
        plus = 100 * s_p / s_tr if s_tr else 0.0
        minus = 100 * s_m / s_tr if s_tr else 0.0
        plus_out[i + 1], minus_out[i + 1] = plus, minus
        dxs.append(0.0 if plus + minus == 0 else 100 * abs(plus - minus) / (plus + minus))
    adx_values = {}
    adx = sum(dxs[:m]) / m
    adx_values[n + m - 1] = adx
    for j in range(m, len(dxs)):
        adx = (adx * (m - 1) + dxs[j]) / m
        adx_values[n + j] = adx
    return plus_out, minus_out, adx_values


def test_dmi_and_adx_match_wilders_sum_form_reference() -> None:
    high, low, close = candles(150, seed=21)
    result = dmi_adx(high, low, close, 14, 14)
    plus, minus, adx_values = reference_dmi(high, low, close, 14, 14)
    assert first_valid(result.plus_di) == 14
    assert first_valid(result.adx) == 27  # 2*14 - 1
    for t, value in plus.items():
        assert result.plus_di[t] == pytest.approx(value, abs=1e-9)
        assert result.minus_di[t] == pytest.approx(minus[t], abs=1e-9)
    for t, value in adx_values.items():
        assert result.adx[t] == pytest.approx(value, abs=1e-9)


def test_dmi_stays_in_range_and_follows_the_trend() -> None:
    up = [float(i) for i in range(60)]
    result = dmi_adx([v + 0.5 for v in up], [v - 0.5 for v in up], up, 14, 14)
    assert result.plus_di[40] > result.minus_di[40]  # type: ignore[operator]
    for series in (result.plus_di, result.minus_di, result.dx, result.adx):
        assert all(v is None or 0.0 <= v <= 100.0 for v in series)


def test_dmi_flat_market_is_zero_everywhere_never_nan() -> None:
    flat = [10.0] * 60
    result = dmi_adx(flat, flat, flat, 14, 14)
    for series in (result.plus_di, result.minus_di, result.dx, result.adx):
        assert all(v is None or v == 0.0 for v in series)


# -- ROC ------------------------------------------------------------------------------------------
def test_roc_percentage_change_over_n_bars_starts_at_n() -> None:
    result = roc([100.0, 110.0, 121.0, 133.1], 2)
    assert result.values[:2] == [None, None]
    assert result.values[2] == pytest.approx(21.0)
    assert result.values[3] == pytest.approx(21.0)
    assert result.states[:2] == [PointState.WARMUP] * 2
    assert result.states[2] is PointState.VALID


def test_roc_zero_denominator_has_no_value_and_no_infinity() -> None:
    result = roc([0.0, 5.0, 6.0], 1)
    assert result.values == [None, None, pytest.approx(20.0)]
    assert result.states[1] is PointState.INVALID_INPUT_DENOMINATOR


# -- OBV ------------------------------------------------------------------------------------------
def test_obv_platform_seed_is_zero_and_talib_seeds_the_first_volume() -> None:
    close = [10.0, 11.0, 11.0, 10.5, 12.0]
    volume = [100.0, 50.0, 30.0, 20.0, 10.0]
    assert obv(close, volume) == [0.0, 50.0, 50.0, 30.0, 40.0]
    assert obv(close, volume, CompatibilityProfile.TALIB_0_7_1) == [
        100.0,
        150.0,
        150.0,
        130.0,
        140.0,
    ]
    assert obv([], []) == []


def test_obv_is_path_dependent_which_is_why_it_needs_history() -> None:
    close, volume = walk(100), [10.0] * 100
    full = obv(close, volume)
    tail_only = obv(close[50:], volume[50:])
    assert full[-1] != tail_only[-1] or full[50] == 0.0  # a viewport-only run has another baseline
    assert tail_only[0] == 0.0


# -- VWAP -----------------------------------------------------------------------------------------
def test_vwap_is_cumulative_and_resets_at_each_anchor() -> None:
    high = low = close = [10.0, 20.0, 30.0, 40.0]
    volume = [1.0, 1.0, 2.0, 1.0]
    result = vwap(high, low, close, volume, ["mon", "mon", "mon", "tue"])
    assert result.values[0] == 10.0
    assert result.values[1] == pytest.approx(15.0)
    assert result.values[2] == pytest.approx((10 + 20 + 60) / 4)
    assert result.values[3] == 40.0  # a new session: nothing carried over


def test_vwap_without_volume_is_unavailable_then_carries_over_zero_volume_bars() -> None:
    high = low = close = [10.0, 20.0, 30.0]
    result = vwap(high, low, close, [0.0, 2.0, 0.0], ["s"] * 3)
    assert result.values == [None, 20.0, 20.0]
    assert result.states == [PointState.UNAVAILABLE_VOLUME, PointState.VALID, PointState.VALID]


def test_vwap_uses_the_typical_price_and_rejects_negative_volume() -> None:
    result = vwap([12.0], [6.0], [9.0], [5.0], ["s"])
    assert result.values == [9.0]  # (12+6+9)/3
    with pytest.raises(IndicatorParameterError):
        vwap([1.0], [1.0], [1.0], [-1.0], ["s"])


# -- sources and general contracts ---------------------------------------------------------------
def test_price_sources() -> None:
    o, h, lo, c = [1.0], [4.0], [2.0], [3.0]
    assert price_source(IndicatorSource.HL2, o, h, lo, c) == [3.0]
    assert price_source(IndicatorSource.HLC3, o, h, lo, c) == [3.0]
    assert price_source(IndicatorSource.OHLC4, o, h, lo, c) == [2.5]
    assert price_source(IndicatorSource.CLOSE, o, h, lo, c) == [3.0]
    assert not hasattr(IndicatorSource, "VOLUME")  # volume is never a generic price source


def test_series_of_different_lengths_are_rejected() -> None:
    with pytest.raises(IndicatorParameterError):
        atr([1.0, 2.0], [1.0], [1.0, 2.0], 1)
    with pytest.raises(IndicatorParameterError):
        obv([1.0, 2.0], [1.0])


def test_nothing_ever_produces_nan_or_infinity() -> None:
    high, low, close = candles(300, seed=99)
    volume = [abs(c) * 10 for c in close]
    everything = [
        sma(close, 9),
        ema(close, 9),
        wma(close, 9),
        rma(close, 9),
        rsi(close, 14),
        *macd(close).__dict__.values(),
        *bollinger(close).__dict__.values(),
        atr(high, low, close, 14),
        natr(high, low, close, 14),
        *stochastic(high, low, close).__dict__.values(),
        *dmi_adx(high, low, close).__dict__.values(),
        roc(close, 9).values,
        obv(close, volume),
        vwap(high, low, close, volume, [i // 78 for i in range(300)]).values,
        vwma(close, volume, 20),
    ]
    for series in everything:
        assert len(series) == 300
        assert all(v is None or math.isfinite(v) for v in series)
