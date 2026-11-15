"""A computed average must be storable.

Found live (2026-11-06): a Coinbase minute whose trades averaged to a repeating decimal (28 digits)
made the store refuse it, and the writer retried it every second for ever, holding back every bar
behind it. The ratio is now taken at the storage scale, and a bar the store still cannot hold is set
aside and counted."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from tests.unit.marketdata.test_canonical_models import make_bar
from tests.unit.marketdata.test_livebars_freshness import T0, trade
from trading_platform.marketdata.aggregation import derive_bars
from trading_platform.marketdata.livebars import build_bars_from_trades
from trading_platform.marketdata.models import NS_PER_SECOND, STORAGE_DECIMALS, ratio
from trading_platform.marketdata.parquet_store import storage_problem

MIN = 60 * NS_PER_SECOND


def _decimals(value: Decimal) -> int:
    exponent = value.as_tuple().exponent
    assert isinstance(exponent, int)
    return -exponent


class TestRatio:
    def test_a_repeating_decimal_is_rounded_once_to_the_storage_scale(self) -> None:
        third = ratio(Decimal(1), Decimal(3))
        assert third == Decimal("0.333333333333333333")
        assert _decimals(third) == STORAGE_DECIMALS

    def test_rounds_half_to_even_not_always_up(self) -> None:
        assert ratio(Decimal("1"), Decimal("2") * Decimal(10) ** 19) == Decimal("0E-18")
        assert ratio(Decimal("15"), Decimal("10") ** 19) == Decimal("2E-18")  # 1.5e-18 -> 2e-18
        assert ratio(Decimal("25"), Decimal("10") ** 19) == Decimal("2E-18")  # 2.5e-18 -> 2e-18

    def test_an_exact_quotient_keeps_its_value(self) -> None:
        assert ratio(Decimal("85000.5"), Decimal(1)) == Decimal("85000.5")
        assert ratio(Decimal(20) + 12 + 9 + 44, Decimal(8)) == Decimal("10.625")

    def test_a_large_notional_does_not_overflow_the_default_context(self) -> None:
        value = ratio(Decimal("123456789012345678901234567890.5"), Decimal(3))
        assert value == Decimal("41152263004115226300411522630.166666666666666667")

    def test_dividing_by_zero_is_still_an_error(self) -> None:
        with pytest.raises(ZeroDivisionError):
            ratio(Decimal(1), Decimal(0))


class TestLiveBars:
    def test_a_minute_whose_trades_average_to_a_repeating_decimal_is_storable(self) -> None:
        trades = [
            trade(1, "85000.1", "0.30000001"),
            trade(20, "85001.7", "0.7"),
            trade(40, "84999.9", "0.00000003"),
        ]
        (bar,) = build_bars_from_trades(trades, 60, now_ns=T0 + 5 * MIN)
        assert bar.vwap is not None and _decimals(bar.vwap) == STORAGE_DECIMALS
        assert storage_problem(bar) is None

    def test_the_average_is_still_the_trade_weighted_one(self) -> None:
        trades = [
            trade(1, "10", "2"),
            trade(20, "12", "1"),
            trade(59, "9", "1"),
            trade(30, "11", "4"),
        ]
        (bar,) = build_bars_from_trades(trades, 60, now_ns=T0 + 5 * MIN)
        assert bar.vwap == Decimal("10.625")


class TestDerivedBars:
    def test_a_derived_vwap_is_stored_at_the_storage_scale(self) -> None:
        start = T0 - (T0 % (300 * NS_PER_SECOND))  # an aligned five-minute boundary
        minutes = [
            replace(
                make_bar(start + i * MIN),
                vwap=ratio(Decimal(10 * i + 1), Decimal(7)),
                volume=Decimal(i + 1),
            )
            for i in range(5)
        ]
        (derived,) = derive_bars(minutes, 300, now_ns=T0 + 10 * MIN).bars
        assert derived.vwap is not None and _decimals(derived.vwap) <= STORAGE_DECIMALS
        assert storage_problem(derived) is None

    def test_without_the_rounding_the_same_average_would_be_refused(self) -> None:
        # the sum of weights below makes a repeating decimal; the unrounded quotient is not storable
        raw = Decimal(10 * 1 + 1) / Decimal(7) * Decimal(3) / Decimal(15)
        assert storage_problem(replace(make_bar(T0), vwap=raw)) is not None


class TestStorageProblem:
    def test_a_bar_with_too_many_decimals_is_named_not_rounded(self) -> None:
        bar = replace(make_bar(T0), vwap=Decimal(1) / Decimal(3))
        problem = storage_problem(bar)
        assert problem is not None and "data loss" in problem
        assert bar.vwap == Decimal(1) / Decimal(3)  # the bar itself was not touched

    def test_an_ordinary_bar_has_none(self) -> None:
        assert storage_problem(make_bar(T0)) is None

    def test_the_reason_is_short(self) -> None:
        assert (
            len(storage_problem(replace(make_bar(T0), vwap=Decimal(1) / Decimal(3))) or "") <= 200
        )
