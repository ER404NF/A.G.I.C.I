"""Remaining M6.347 inventory items that had no direct test yet (registry, sources, boundaries)."""

from __future__ import annotations

import pytest

from tests.unit.indicators.test_incremental_and_quality import market_bars
from tests.unit.indicators.test_kernels import candles, walk
from trading_platform.indicators.kernels import (
    IndicatorSource,
    atr,
    bollinger,
    ema,
    macd,
    obv,
    price_source,
    rma,
    roc,
    sma,
    stochastic,
    true_range,
    wma,
)
from trading_platform.indicators.registry import ALGORITHMS, registry_build_id


# -- registry -------------------------------------------------------------------------------------
def test_ids_are_unique_and_every_definition_is_internally_consistent() -> None:
    assert len(ALGORITHMS) == len({d.indicator_id for d in ALGORITHMS.values()})
    for indicator_id, definition in ALGORITHMS.items():
        assert definition.indicator_id == indicator_id
        assert definition.version
        assert len(definition.outputs) == len(set(definition.outputs))  # output keys unique
        assert len({p.name for p in definition.params}) == len(definition.params)


def test_the_registry_build_id_is_stable_and_reacts_to_a_definition_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dataclasses import replace

    from trading_platform.indicators import registry

    first = registry_build_id()
    assert first == registry_build_id() and len(first) == 32
    changed = {**registry.ALGORITHMS, "sma": replace(registry.ALGORITHMS["sma"], version="2")}
    monkeypatch.setattr(registry, "ALGORITHMS", changed)
    assert registry.registry_build_id() != first


# -- sources (M6.347 13-16) ----------------------------------------------------------------------
def test_the_single_column_sources() -> None:
    o, h, lo, c = [1.0, 2.0], [4.0, 5.0], [0.5, 1.5], [3.0, 3.5]
    assert price_source(IndicatorSource.OPEN, o, h, lo, c) == o
    assert price_source(IndicatorSource.HIGH, o, h, lo, c) == h
    assert price_source(IndicatorSource.LOW, o, h, lo, c) == lo
    assert price_source(IndicatorSource.CLOSE, o, h, lo, c) == c


# -- length 1 and small options ------------------------------------------------------------------
@pytest.mark.parametrize("kernel", [sma, ema, wma, rma])
def test_length_one_is_the_input_itself(kernel) -> None:  # type: ignore[no-untyped-def]
    data = walk(30)
    assert kernel(data, 1) == pytest.approx(data)


def test_macd_with_signal_length_one_and_a_constant_series() -> None:
    data = walk(80)
    result = macd(data, 12, 26, 1)
    assert result.signal[25] == pytest.approx(result.macd[25])  # signal(1) is the MACD itself
    assert all(h == pytest.approx(0.0, abs=1e-12) for h in result.histogram if h is not None)
    flat = macd([10.0] * 80)
    assert all(v == pytest.approx(0.0, abs=1e-12) for v in flat.macd if v is not None)
    assert all(v == pytest.approx(0.0, abs=1e-12) for v in flat.histogram if v is not None)


def test_bollinger_multiplier_zero_and_every_basis_option() -> None:
    data = walk(60)
    zero = bollinger(data, 20, 0.0)
    assert zero.upper[30] == zero.basis[30] == zero.lower[30]
    for basis, kernel in (("SMA", sma), ("EMA", ema), ("WMA", wma), ("RMA", rma)):
        result = bollinger(data, 20, 2.0, basis=basis)
        assert result.basis == kernel(data, 20), basis
        assert result.upper[40] > result.basis[40] > result.lower[40]  # type: ignore[operator]


# -- true range branches, ATR bound --------------------------------------------------------------
def test_each_true_range_branch_can_win() -> None:
    # bar 1 high-low wins, bar 2 |high - prev close| wins, bar 3 |low - prev close| wins
    high = [10.0, 12.0, 20.0, 15.0]
    low = [9.0, 9.0, 18.0, 5.0]
    close = [10.0, 11.0, 19.0, 6.0]
    tr = true_range(high, low, close)
    assert tr[1] == 3.0  # high - low
    assert tr[2] == 9.0  # high - previous close (20 - 11)
    assert tr[3] == 14.0  # previous close - low (19 - 5)... |5 - 19|


def test_atr_is_never_negative() -> None:
    high, low, close = candles(300, seed=17)
    assert all(v >= 0 for v in atr(high, low, close, 14) if v is not None)


# -- stochastic bounds ---------------------------------------------------------------------------
def test_stochastic_k_and_d_stay_within_0_and_100() -> None:
    high, low, close = candles(300, seed=23)
    result = stochastic(high, low, close, 14, 3, 3)
    for series in (result.fast_k, result.k, result.d):
        assert all(0.0 <= v <= 100.0 for v in series if v is not None)


# -- OBV zero volume and ROC sign ----------------------------------------------------------------
def test_zero_volume_bars_do_not_move_obv() -> None:
    assert obv([1.0, 2.0, 1.0, 3.0], [5.0, 0.0, 0.0, 4.0]) == [0.0, 0.0, 0.0, 4.0]
    assert roc([2.0, 1.0], 1).values[1] == pytest.approx(-50.0)


# -- one bar load for several instances ----------------------------------------------------------
async def test_several_instances_share_one_bar_load() -> None:
    from tests.unit.indicators.test_service import FakeBars, calculate, request

    fake = FakeBars(market_bars(400))
    bundle = await calculate(
        fake, [request("rsi", "a"), request("sma", "b"), request("macd", "c")], 300, 400
    )
    assert len(bundle.series) == 3
    assert len(fake.calls) == 1  # the pre-roll was enough: one M4 read served all three
