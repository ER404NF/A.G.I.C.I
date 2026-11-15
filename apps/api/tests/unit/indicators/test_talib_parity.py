"""
The indicator kernels against TA-Lib, the external oracle M6.143-M6.152 names (CLOSEOUT 06-01).

The hand-derived vectors in `test_golden_vectors.py` are independent of the code but small; these
run the same kernels over 1,500 bars of a seeded random walk and compare every value with TA-Lib
0.8.3 (`parity` dependency group: NumPy + TA-Lib, development only). Result, written here so a
reader does not have to rerun it:

* EXACT (1e-9): SMA, EMA, WMA, RSI, Bollinger Bands, True Range, ATR, Stochastic, ROC, and OBV under
  the `TALIB_0_7_1` profile.
* SAME FORMULA, DIFFERENT SEED: MACD, +DI, -DI and ADX start their smoothing from a different first
  value than TA-Lib's, so the two series differ at the start and converge as the seed's weight
  decays ((1 - 1/n) per bar for Wilder smoothing). Past a stated horizon they agree to 1e-9; before
  it they are asserted to differ, so a change of seeding cannot happen unnoticed.
* OBV under `PLATFORM_V1` starts at 0, TA-Lib at the first bar's volume: the series differ by
  exactly that constant.

TradingView reference vectors are not here: there is no citable source for them in this repository
(CLOSEOUT 06-07).
"""

from __future__ import annotations

import random
from collections.abc import Sequence

import pytest

np = pytest.importorskip("numpy")
talib = pytest.importorskip("talib")

from trading_platform.indicators import kernels as k  # noqa: E402

N = 1500
TOLERANCE = 1e-9


def _walk() -> tuple[list[float], list[float], list[float], list[float]]:
    rng = random.Random(20260713)
    close: list[float] = []
    price = 100.0
    for _ in range(N):
        price = max(1.0, price + rng.uniform(-2, 2))
        close.append(price)
    high = [c + rng.uniform(0, 1.5) for c in close]
    low = [c - rng.uniform(0, 1.5) for c in close]
    volume = [float(rng.randint(100, 10_000)) for _ in range(N)]
    return close, high, low, volume


CLOSE, HIGH, LOW, VOLUME = _walk()


def _a(values: Sequence[float]):  # type: ignore[no-untyped-def]
    return np.array(values, dtype=float)


def _worst(ours: Sequence[float | None], theirs, start: int = 0) -> float:  # type: ignore[no-untyped-def]
    """The largest difference over the indices from `start` where BOTH series have a value."""

    worst = 0.0
    compared = 0
    for index in range(start, N):
        mine, other = ours[index], theirs[index]
        if mine is None or np.isnan(other):
            continue
        compared += 1
        worst = max(worst, abs(mine - float(other)))
    assert compared > 1000, f"only {compared} values compared"
    return worst


def _exact(ours: Sequence[float | None], theirs) -> None:  # type: ignore[no-untyped-def]
    assert _worst(ours, theirs) < TOLERANCE


def test_sma_ema_wma_match_ta_lib() -> None:
    _exact(k.sma(CLOSE, 20), talib.SMA(_a(CLOSE), 20))
    _exact(k.ema(CLOSE, 20), talib.EMA(_a(CLOSE), 20))
    _exact(k.wma(CLOSE, 20), talib.WMA(_a(CLOSE), 20))


def test_rsi_matches_ta_lib_item_74() -> None:
    _exact(k.rsi(CLOSE, 14), talib.RSI(_a(CLOSE), 14))


def test_bollinger_bands_match_ta_lib_item_107() -> None:
    bands = k.bollinger(CLOSE, 20, 2.0)
    upper, middle, lower = talib.BBANDS(_a(CLOSE), 20, 2, 2, 0)
    _exact(bands.upper, upper)
    _exact(bands.basis, middle)
    _exact(bands.lower, lower)


def test_true_range_and_atr_match_ta_lib_item_122() -> None:
    _exact(k.true_range(HIGH, LOW, CLOSE), talib.TRANGE(_a(HIGH), _a(LOW), _a(CLOSE)))
    _exact(k.atr(HIGH, LOW, CLOSE, 14), talib.ATR(_a(HIGH), _a(LOW), _a(CLOSE), 14))


def test_stochastic_matches_ta_lib_item_138() -> None:
    result = k.stochastic(HIGH, LOW, CLOSE, 14, 3, 3)
    slow_k, slow_d = talib.STOCH(_a(HIGH), _a(LOW), _a(CLOSE), 14, 3, 0, 3, 0)
    _exact(result.k, slow_k)
    _exact(result.d, slow_d)


def test_rsi_of_a_flat_window_is_zero_here_but_fifty_in_ta_lib_0_8_3() -> None:
    """
    A FINDING, not a match: M6.33 says TA-Lib returns 0 when avgGain + avgLoss == 0 and that
    PLATFORM_V1 "matches current TA-Lib". The installed TA-Lib (0.8.3) returns 50. PLATFORM_V1 keeps
    the locked 0 (the spec decides the platform's value); the two agree again as soon as there is
    any movement.
    """

    flat = [50.0] * 40 + [51.0, 50.0, 52.0, 52.0, 52.0] + [52.0] * 30
    ours = k.rsi(flat, 14)
    theirs = talib.RSI(np.array(flat, dtype=float), 14)
    assert ours[14:40] == [0.0] * 26
    assert [float(v) for v in theirs[14:40]] == [50.0] * 26
    for mine, other in zip(ours[40:], theirs[40:], strict=True):
        assert mine is not None and abs(mine - float(other)) < TOLERANCE


def test_roc_matches_ta_lib_item_190() -> None:
    _exact(k.roc(CLOSE, 9).values, talib.ROC(_a(CLOSE), 9))


def test_obv_matches_ta_lib_under_the_ta_lib_profile() -> None:
    profile = k.CompatibilityProfile.TALIB_0_7_1
    _exact(k.obv(CLOSE, VOLUME, profile=profile), talib.OBV(_a(CLOSE), _a(VOLUME)))


def test_obv_default_profile_differs_from_ta_lib_by_exactly_the_first_volume() -> None:
    ours = k.obv(CLOSE, VOLUME)
    theirs = talib.OBV(_a(CLOSE), _a(VOLUME))
    offsets = {round(float(theirs[i]) - ours[i], 6) for i in range(N)}
    assert offsets == {VOLUME[0]}


def test_macd_has_ta_lib_values_once_the_seeding_difference_has_decayed_item_91() -> None:
    ours = k.macd(CLOSE, 12, 26, 9)
    line, signal, histogram = talib.MACD(_a(CLOSE), 12, 26, 9)
    # the documented difference: the series start at different bars and differ until the seed fades

    def first(values):  # type: ignore[no-untyped-def]
        return next(i for i, v in enumerate(values) if v is not None and not np.isnan(v))

    assert (first(ours.macd), first(line)) == (25, 33)
    assert first(ours.signal) == first(signal) == 33
    assert _worst(ours.macd, line, start=0) > 1e-3
    for name, mine, theirs in (
        ("line", ours.macd, line),
        ("signal", ours.signal, signal),
        ("histogram", ours.histogram, histogram),
    ):
        assert _worst(mine, theirs, start=200) < TOLERANCE, name


def test_directional_movement_and_adx_have_ta_lib_values_after_the_seed_decays_item_180() -> None:
    ours = k.dmi_adx(HIGH, LOW, CLOSE, 14, 14)
    plus = talib.PLUS_DI(_a(HIGH), _a(LOW), _a(CLOSE), 14)
    minus = talib.MINUS_DI(_a(HIGH), _a(LOW), _a(CLOSE), 14)
    adx = talib.ADX(_a(HIGH), _a(LOW), _a(CLOSE), 14)
    for name, mine, theirs, horizon in (
        ("+DI", ours.plus_di, plus, 400),
        ("-DI", ours.minus_di, minus, 400),
        ("ADX", ours.adx, adx, 450),
    ):
        assert _worst(mine, theirs, start=0) > 1e-3, (
            f"{name}: the early seeding difference vanished"
        )
        assert _worst(mine, theirs, start=horizon) < TOLERANCE, name
