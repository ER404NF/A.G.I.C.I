"""Indicator calculation kernels (M6.20-M6.70), compatibility profile ``PLATFORM_V1``.

Pure functions over plain ``float`` sequences (IEEE-754 float64, M6.7). NumPy is NOT installed in
this environment (M6.1 names it as the production runtime), so the kernels are written as
straightforward recurrences over Python floats: sequential recurrences give the same double
arithmetic either way. Swapping in NumPy later must not change the results; the tests pin them.

Conventions shared by every kernel:

* the input is the ACTUAL sequence of canonical bars (M6.14): a length-14 window is 14 supplied
  bars, never 14 wall-clock minutes with fabricated filler;
* the output has the same length as the input; ``None`` means "no value" (warm-up or undefined),
  never ``0`` (M6.12). Where the reason matters the kernel also returns a state per point;
* no kernel ever emits ``inf`` or ``nan``.

The first valid index of each indicator is the M6.71 warm-up table.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from trading_platform.indicators.recursion import (
    BEFORE_ANCHOR,
    AtrStepper,
    DmiStepper,
    MacdStepper,
    ObvStepper,
    RsiStepper,
    VwapStepper,
    ema_stepper,
    rma_stepper,
    rsi_value,
    true_range_of,
)

Series = list[float | None]

REBASE_INTERVAL = 4096  # M6.22: rebuild the SMA running sum from the window this often


class CompatibilityProfile(StrEnum):
    PLATFORM_V1 = "PLATFORM_V1"
    TALIB_0_7_1 = "TALIB_0_7_1"  # differs only where the spec says so (OBV seed)
    # Named by the spec (M6.3) but NOT implemented: bit parity with TradingView is unverified, so
    # the registry refuses it instead of quietly computing PLATFORM_V1 under that label.
    TRADINGVIEW_V6_REFERENCE = "TRADINGVIEW_V6_REFERENCE"


class PointState(StrEnum):
    VALID = "VALID"
    WARMUP = "WARMUP"
    INVALID_INPUT_DENOMINATOR = "INVALID_INPUT_DENOMINATOR"  # ROC with x[t-n] == 0
    UNAVAILABLE_VOLUME = "UNAVAILABLE_VOLUME"  # VWAP before any volume exists


@dataclass(frozen=True)
class StatefulSeries:
    values: Series
    states: list[PointState]


class IndicatorParameterError(ValueError):
    """A parameter is invalid; the message says which and why (never silently corrected)."""


def _need_period(name: str, value: int, minimum: int = 1) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise IndicatorParameterError(f"{name} must be an integer >= {minimum}, got {value!r}")


def require_volume(volume: float) -> None:
    """M6.21: a negative volume is an error for every indicator that weights by it, never a
    value to clamp or flip. (A NaN or infinite volume is refused earlier, by the engine.)"""

    if volume < 0:
        raise IndicatorParameterError("volume cannot be negative")


def _first_valid(values: Sequence[float | None]) -> int:
    """Index of the first non-None value; everything after it must be valid (a warm-up prefix is
    the only allowed gap: an indicator input never has holes inside)."""

    first = next((i for i, v in enumerate(values) if v is not None), len(values))
    if any(v is None for v in values[first:]):
        raise IndicatorParameterError(
            "an indicator input may only have missing values at its start"
        )
    return first


def _pad(prefix: int, tail: Series) -> Series:
    return [None] * prefix + tail


# -- moving averages ------------------------------------------------------------------------------
def sma(values: Sequence[float | None], n: int) -> Series:
    """M6.20-M6.22. First valid index n-1. Rolling sum, rebuilt from the window every
    ``REBASE_INTERVAL`` updates so floating error cannot accumulate."""

    _need_period("length", n)
    start = _first_valid(values)
    data = [float(v) for v in values[start:] if v is not None]
    out: Series = []
    total = 0.0
    updates = 0
    for i, x in enumerate(data):
        total += x
        if i >= n:
            total -= data[i - n]
            updates += 1
            if updates % REBASE_INTERVAL == 0:
                total = math.fsum(data[i - n + 1 : i + 1])
        out.append(total / n if i >= n - 1 else None)
    return _pad(start, out)


def ema(values: Sequence[float | None], n: int) -> Series:
    """M6.23-M6.24. alpha = 2/(n+1); seeded with the SMA of the first n values (index n-1)."""

    _need_period("length", n)
    start = _first_valid(values)
    stepper = ema_stepper(n)
    return _pad(start, [stepper.update(float(v)) for v in values[start:] if v is not None])


def wma(values: Sequence[float | None], n: int) -> Series:
    """M6.26-M6.27. Weights 1..n (oldest..newest) over n(n+1)/2, kept as a plain sum and a
    weighted sum: W_new = W_old - S_old + n * x_new."""

    _need_period("length", n)
    start = _first_valid(values)
    data = [float(v) for v in values[start:] if v is not None]
    denominator = n * (n + 1) / 2.0
    out: Series = [None] * len(data)
    if len(data) < n:
        return _pad(start, out)
    plain = math.fsum(data[:n])
    weighted = math.fsum((k + 1) * data[k] for k in range(n))
    out[n - 1] = weighted / denominator
    for i in range(n, len(data)):
        weighted = weighted - plain + n * data[i]
        plain = plain - data[i - n] + data[i]
        out[i] = weighted / denominator
    return _pad(start, out)


def rma(values: Sequence[float | None], n: int) -> Series:
    """M6.28. Wilder smoothing, alpha = 1/n; seeded with the mean of the first n values."""

    _need_period("length", n)
    start = _first_valid(values)
    stepper = rma_stepper(n)
    return _pad(start, [stepper.update(float(v)) for v in values[start:] if v is not None])


def vwma(values: Sequence[float], volume: Sequence[float], n: int) -> Series:
    """M6.69. sum(x*v) / sum(v) over the window; undefined (None) when the window has no volume."""

    _need_period("length", n)
    _same_length(values, volume)
    for v in volume:
        require_volume(v)
    out: Series = [None] * len(values)
    for i in range(n - 1, len(values)):
        window_volume = math.fsum(volume[i - n + 1 : i + 1])
        if window_volume > 0:
            weighted = math.fsum(values[j] * volume[j] for j in range(i - n + 1, i + 1))
            out[i] = weighted / window_volume
    return out


# -- oscillators ----------------------------------------------------------------------------------
def rsi(values: Sequence[float], n: int = 14) -> Series:
    """M6.30-M6.33. First valid index n. Gains/losses seeded with the mean of the first n changes,
    then Wilder recurrence; RSI = 100*G/(G+L). Both zero -> 0, loss zero -> 100, gain zero -> 0."""

    _need_period("length", n)
    stepper = RsiStepper(n)
    return [stepper.update(x) for x in values]


def _rsi_value(avg_gain: float, avg_loss: float) -> float:
    return rsi_value(avg_gain, avg_loss)


def roc(values: Sequence[float], n: int = 9) -> StatefulSeries:
    """M6.63-M6.64. (x_t / x_{t-n} - 1) * 100; first valid index n. A zero denominator is
    INVALID_INPUT_DENOMINATOR with no value (never infinity)."""

    _need_period("length", n)
    out: Series = [None] * len(values)
    states = [PointState.WARMUP] * len(values)
    for t in range(n, len(values)):
        base = values[t - n]
        if base == 0.0:
            states[t] = PointState.INVALID_INPUT_DENOMINATOR
        else:
            out[t] = (values[t] / base - 1.0) * 100.0
            states[t] = PointState.VALID
    return StatefulSeries(out, states)


@dataclass(frozen=True)
class MacdResult:
    macd: Series
    signal: Series
    histogram: Series


def macd(values: Sequence[float], fast: int = 12, slow: int = 26, signal: int = 9) -> MacdResult:
    """M6.35-M6.37. MACD = EMA(fast) - EMA(slow) from index slow-1; signal = EMA(MACD, signal) and
    the histogram from index slow+signal-2. fast < slow is required, never silently swapped."""

    _need_period("fast", fast)
    _need_period("slow", slow, 2)
    _need_period("signal", signal)
    if fast >= slow:
        raise IndicatorParameterError(f"fast ({fast}) must be smaller than slow ({slow})")
    stepper = MacdStepper(fast, slow, signal)
    line: Series = []
    signal_line: Series = []
    histogram: Series = []
    for x in values:
        value, signal_value, hist = stepper.update(x)
        line.append(value)
        signal_line.append(signal_value)
        histogram.append(hist)
    return MacdResult(line, signal_line, histogram)


@dataclass(frozen=True)
class BollingerResult:
    upper: Series
    basis: Series
    lower: Series


def bollinger(
    values: Sequence[float], n: int = 20, multiplier: float = 2.0, basis: str = "SMA"
) -> BollingerResult:
    """M6.39-M6.42. basis +/- k * population standard deviation (ddof = 0) of the RAW source
    window, whichever moving average the basis is (M6.41)."""

    _need_period("length", n)
    if not math.isfinite(multiplier) or multiplier < 0:
        raise IndicatorParameterError(
            f"multiplier must be a finite number >= 0, got {multiplier!r}"
        )
    averages = {"SMA": sma, "EMA": ema, "WMA": wma, "RMA": rma}
    if basis not in averages:
        raise IndicatorParameterError(f"basis must be one of {sorted(averages)}, got {basis!r}")
    middle = averages[basis](values, n)
    upper: Series = [None] * len(values)
    lower: Series = [None] * len(values)
    for t in range(n - 1, len(values)):
        centre = middle[t]
        if centre is None:
            continue
        window = values[t - n + 1 : t + 1]
        mean = math.fsum(window) / n
        # two-pass variance: numerically stable and never negative (M6.42)
        deviation = math.sqrt(math.fsum((x - mean) ** 2 for x in window) / n)
        upper[t] = centre + multiplier * deviation
        lower[t] = centre - multiplier * deviation
    return BollingerResult(upper, middle, lower)


@dataclass(frozen=True)
class StochasticResult:
    fast_k: Series
    k: Series
    d: Series


def stochastic(
    high: Sequence[float],
    low: Sequence[float],
    close: Sequence[float],
    period_k: int = 14,
    smooth_k: int = 3,
    period_d: int = 3,
) -> StochasticResult:
    """M6.47-M6.49. FastK = 100*(C-LL)/(HH-LL), or 0 when HH == LL (M6.48); K and D are SMAs."""

    _need_period("period_k", period_k)
    _need_period("smooth_k", smooth_k)
    _need_period("period_d", period_d)
    _same_length(high, low)
    _same_length(high, close)
    fast: Series = [None] * len(close)
    for t in range(period_k - 1, len(close)):
        highest = max(high[t - period_k + 1 : t + 1])
        lowest = min(low[t - period_k + 1 : t + 1])
        spread = highest - lowest
        fast[t] = 0.0 if spread == 0.0 else 100.0 * (close[t] - lowest) / spread
    k_line = sma(fast, smooth_k)
    d_line = sma(k_line, period_d)
    return StochasticResult(fast, k_line, d_line)


# -- volatility -----------------------------------------------------------------------------------
def true_range(high: Sequence[float], low: Sequence[float], close: Sequence[float]) -> Series:
    """M6.44-M6.45. Index 0 has no value (no previous close): PLATFORM_V1 follows TA-Lib and does
    NOT use high-low for the first bar. The previous close is the previous canonical bar's, so
    a session gap is captured on purpose (M6.46)."""

    _same_length(high, low)
    _same_length(high, close)
    out: Series = [None] * len(close)
    for t in range(1, len(close)):
        out[t] = true_range_of(high[t], low[t], close[t - 1])
    return out


def atr(high: Sequence[float], low: Sequence[float], close: Sequence[float], n: int = 14) -> Series:
    """M6.44. First valid index n: the mean of TR 1..n, then Wilder recurrence."""

    _need_period("length", n)
    _same_length(high, low)
    _same_length(high, close)
    stepper = AtrStepper(n)
    return [stepper.update(h, low[i], close[i]) for i, h in enumerate(high)]


def natr(
    high: Sequence[float], low: Sequence[float], close: Sequence[float], n: int = 14
) -> Series:
    """M6.70. 100 * ATR / close, undefined where close is zero."""

    average = atr(high, low, close, n)
    return [
        None if a is None or c == 0.0 else 100.0 * a / c
        for a, c in zip(average, close, strict=True)
    ]


# -- trend strength -------------------------------------------------------------------------------
@dataclass(frozen=True)
class DmiResult:
    plus_di: Series
    minus_di: Series
    dx: Series
    adx: Series


def dmi_adx(
    high: Sequence[float],
    low: Sequence[float],
    close: Sequence[float],
    di_length: int = 14,
    adx_smoothing: int = 14,
) -> DmiResult:
    """M6.57-M6.62. Wilder smoothing of +DM, -DM and TR (mean seed at index di_length); DI =
    100*smoothed DM / smoothed TR (0 when TR is 0); DX = 100*|+DI - -DI| / (+DI + -DI) (0 when the
    sum is 0, always: the documented PLATFORM_V1 policy, unlike TA-Lib's carry-forward); ADX =
    mean of the first ``adx_smoothing`` DX values, then Wilder recurrence."""

    _need_period("di_length", di_length)
    _need_period("adx_smoothing", adx_smoothing)
    _same_length(high, low)
    _same_length(high, close)
    stepper = DmiStepper(di_length, adx_smoothing)
    plus_di: Series = []
    minus_di: Series = []
    dx: Series = []
    adx_line: Series = []
    for t in range(len(close)):
        plus, minus, current_dx, adx_value = stepper.update(high[t], low[t], close[t])
        plus_di.append(plus)
        minus_di.append(minus)
        dx.append(current_dx)
        adx_line.append(adx_value)
    return DmiResult(plus_di, minus_di, dx, adx_line)


# -- volume ---------------------------------------------------------------------------------------
def obv(
    close: Sequence[float],
    volume: Sequence[float],
    profile: CompatibilityProfile = CompatibilityProfile.PLATFORM_V1,
) -> Series:
    """M6.65-M6.67. Cumulative signed volume. PLATFORM_V1 starts at 0 on the first bar; the
    TALIB_0_7_1 profile seeds with the first bar's volume. Path dependent: the caller must run
    it from full history or a checkpoint, never from an arbitrary viewport start."""

    _same_length(close, volume)
    for v in volume:
        require_volume(v)
    stepper = ObvStepper(profile is CompatibilityProfile.TALIB_0_7_1)
    return [stepper.update(c, volume[t]) for t, c in enumerate(close)]


def vwap(
    high: Sequence[float],
    low: Sequence[float],
    close: Sequence[float],
    volume: Sequence[float],
    anchors: Sequence[Hashable],
) -> StatefulSeries:
    """M6.51-M6.56. Cumulative sum(TP*V)/sum(V) since the anchor, where the anchor id per bar
    comes from M4 session metadata (never the browser's midnight). It resets when the anchor id
    changes. With no volume yet the value is None (UNAVAILABLE_VOLUME); a later zero-volume bar
    carries the previous VWAP, because numerator and denominator did not change."""

    _same_length(high, low)
    _same_length(high, close)
    _same_length(high, volume)
    _same_length(high, anchors)
    stepper = VwapStepper()
    out: Series = []
    states: list[PointState] = []
    for t in range(len(close)):
        require_volume(volume[t])
        value = stepper.update(high[t], low[t], close[t], volume[t], anchors[t])
        out.append(value)
        if value is not None:
            states.append(PointState.VALID)
        elif anchors[t] == BEFORE_ANCHOR:
            states.append(PointState.WARMUP)  # the custom anchor instant has not come yet
        else:
            states.append(PointState.UNAVAILABLE_VOLUME)
    return StatefulSeries(out, states)


# -- price sources (M6.9) -------------------------------------------------------------------------
class IndicatorSource(StrEnum):
    OPEN = "OPEN"
    HIGH = "HIGH"
    LOW = "LOW"
    CLOSE = "CLOSE"
    HL2 = "HL2"
    HLC3 = "HLC3"
    OHLC4 = "OHLC4"


def price_source(
    source: IndicatorSource,
    open_: Sequence[float],
    high: Sequence[float],
    low: Sequence[float],
    close: Sequence[float],
) -> list[float]:
    _same_length(open_, high)
    _same_length(open_, low)
    _same_length(open_, close)
    if source is IndicatorSource.OPEN:
        return [float(v) for v in open_]
    if source is IndicatorSource.HIGH:
        return [float(v) for v in high]
    if source is IndicatorSource.LOW:
        return [float(v) for v in low]
    if source is IndicatorSource.CLOSE:
        return [float(v) for v in close]
    if source is IndicatorSource.HL2:
        return [(h + lo) / 2.0 for h, lo in zip(high, low, strict=True)]
    if source is IndicatorSource.HLC3:
        return [(h + lo + c) / 3.0 for h, lo, c in zip(high, low, close, strict=True)]
    return [(o + h + lo + c) / 4.0 for o, h, lo, c in zip(open_, high, low, close, strict=True)]


def _same_length(a: Sequence[object], b: Sequence[object]) -> None:
    if len(a) != len(b):
        raise IndicatorParameterError(f"input series differ in length ({len(a)} vs {len(b)})")
