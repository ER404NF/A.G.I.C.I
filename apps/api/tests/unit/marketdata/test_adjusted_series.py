"""The arithmetic of split-adjusted bars (CLOSEOUT 04-06; ADR-0085; M4.40). No database."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from tests.unit.marketdata.test_canonical_models import MIN, T0, make_bar
from trading_platform.marketdata.adjusted_series import (
    SplitEvent,
    adjust_bar,
    factor_for,
    split_events,
    trading_date,
)
from trading_platform.marketdata.db_models import CorporateActionRow
from trading_platform.marketdata.enums import AdjustmentMode, AggregationOrigin
from trading_platform.marketdata.models import NS_PER_SECOND

D = Decimal


def row(
    action_id: str = "a1",
    action_type: str = "FORWARD_SPLIT",
    effective: date | None = date(2020, 8, 31),
    old: str | None = "1",
    new: str | None = "4",
) -> CorporateActionRow:
    return CorporateActionRow(
        provider_id="alpaca",
        provider_action_id=action_id,
        action_type=action_type,
        symbol="AAPL",
        effective_date=effective,
        process_date=date(2020, 8, 31),
        old_rate=None if old is None else D(old),
        new_rate=None if new is None else D(new),
        details={},
        content_hash="h",
        revision=1,
    )


def event(day: date, ratio: str, action_id: str = "e") -> SplitEvent:
    return SplitEvent(action_id, day, D(ratio))


class TestSplitEvents:
    def test_a_forward_split_becomes_its_ratio(self) -> None:
        events, skipped = split_events([row(old="1", new="4")])
        assert events == [SplitEvent("a1", date(2020, 8, 31), D(4))] and skipped == []

    def test_a_reverse_split_is_a_ratio_below_one(self) -> None:
        events, _ = split_events([row(action_type="REVERSE_SPLIT", old="10", new="1")])
        assert events[0].ratio == D("0.1")

    def test_only_splits_are_events(self) -> None:
        events, skipped = split_events(
            [row("d", "CASH_DIVIDEND"), row("s", "SPIN_OFF"), row("f", "FORWARD_SPLIT")]
        )
        assert [e.action_id for e in events] == ["f"] and skipped == []

    @pytest.mark.parametrize(
        "bad",
        [
            {"effective": None},
            {"old": None},
            {"new": None},
            {"old": "0"},
            {"new": "0"},
            {"old": "-1"},
        ],
    )
    def test_a_split_that_cannot_be_applied_is_skipped_with_its_id_named(
        self, bad: dict[str, Any]
    ) -> None:
        events, skipped = split_events([row("broken", **bad)])
        assert events == [] and len(skipped) == 1 and skipped[0].startswith("broken:")

    def test_the_events_come_back_in_date_order(self) -> None:
        events, _ = split_events(
            [row("late", effective=date(2022, 1, 1)), row("early", effective=date(2019, 1, 1))]
        )
        assert [e.action_id for e in events] == ["early", "late"]


class TestTheFactor:
    def test_a_bar_before_a_split_carries_its_ratio(self) -> None:
        assert factor_for(date(2020, 8, 28), [event(date(2020, 8, 31), "4")]) == D(4)

    def test_a_bar_on_the_ex_date_already_trades_at_the_new_price(self) -> None:
        assert factor_for(date(2020, 8, 31), [event(date(2020, 8, 31), "4")]) == D(1)

    def test_a_bar_after_the_split_is_untouched(self) -> None:
        assert factor_for(date(2020, 9, 1), [event(date(2020, 8, 31), "4")]) == D(1)

    def test_splits_compound_for_bars_before_all_of_them(self) -> None:
        events = [event(date(2014, 6, 9), "7", "a"), event(date(2020, 8, 31), "4", "b")]
        assert factor_for(date(2014, 6, 6), events) == D(28)
        assert factor_for(date(2016, 1, 1), events) == D(4)  # only the later one is still ahead
        assert factor_for(date(2021, 1, 1), events) == D(1)

    def test_a_reverse_split_after_a_forward_split_can_cancel(self) -> None:
        events = [event(date(2020, 1, 1), "2", "a"), event(date(2021, 1, 1), "0.5", "b")]
        assert factor_for(date(2019, 1, 1), events) == D(1)

    def test_no_events_means_no_adjustment(self) -> None:
        assert factor_for(date(2020, 1, 1), []) == D(1)


class TestTheTradingDate:
    def test_it_is_the_exchanges_date_not_utc(self) -> None:
        # 2020-08-28 23:30 in New York is 2020-08-29 03:30 UTC
        ns = int(datetime(2020, 8, 29, 3, 30, tzinfo=UTC).timestamp()) * NS_PER_SECOND
        assert trading_date(ns) == date(2020, 8, 28)
        assert trading_date(ns, "UTC") == date(2020, 8, 29)

    def test_a_daily_bar_stamped_at_new_york_midnight_is_that_day(self) -> None:
        ns = int(datetime(2020, 8, 28, 4, 0, tzinfo=UTC).timestamp()) * NS_PER_SECOND  # EDT
        assert trading_date(ns) == date(2020, 8, 28)


class TestAdjustingABar:
    def test_a_4_for_1_split_divides_prices_and_multiplies_volume(self) -> None:
        raw = make_bar(
            T0,
            open=D("400"),
            high=D("404"),
            low=D("396"),
            close=D("402"),
            volume=D("100"),
            vwap=D("401"),
            trade_count=7,
        )
        out = adjust_bar(raw, D(4), revision=3, observed_at_ns=T0 + 99)
        assert (out.open, out.high, out.low, out.close) == (D(100), D(101), D(99), D("100.5"))
        assert (out.volume, out.vwap, out.trade_count) == (D(400), D("100.25"), 7)

    def test_the_value_of_a_bar_is_unchanged_by_a_split(self) -> None:
        raw = make_bar(
            T0, open=D("400"), high=D("410"), low=D("390"), close=D("402"), volume=D("100")
        )
        out = adjust_bar(raw, D("3"), revision=1, observed_at_ns=T0)
        assert out.close * out.volume == raw.close * raw.volume

    def test_the_series_label_is_a_separate_derived_one_and_raw_is_not_touched(self) -> None:
        raw = make_bar(T0)
        out = adjust_bar(raw, D(2), revision=2, observed_at_ns=T0 + 5)
        assert out.adjustment_mode is AdjustmentMode.DERIVED_CUSTOM
        assert out.aggregation_origin is AggregationOrigin.DERIVED_LOCAL
        assert (out.revision, out.last_observed_at_ns) == (2, T0 + 5)
        assert raw.adjustment_mode is AdjustmentMode.RAW and raw.revision == 1  # frozen original
        assert out.logical_key != raw.logical_key  # the keys differ: they cannot collide

    def test_everything_else_is_carried_over_unchanged(self) -> None:
        raw = make_bar(T0, instrument_id=uuid.UUID(int=9))
        out = adjust_bar(raw, D(2), revision=1, observed_at_ns=T0)
        for name in (
            "instrument_id",
            "provider_id",
            "feed_id",
            "quality",
            "timeframe_seconds",
            "bar_start_ns",
            "bar_end_ns",
            "session_kind",
            "settlement_state",
            "received_at_ns",
        ):
            assert getattr(out, name) == getattr(raw, name), name

    def test_a_missing_vwap_stays_missing(self) -> None:
        assert adjust_bar(make_bar(T0, vwap=None), D(2), revision=1, observed_at_ns=T0).vwap is None

    def test_the_ohlc_invariant_survives_any_positive_factor(self) -> None:
        raw = make_bar(T0, open=D("10"), high=D("12"), low=D("9"), close=D("11"))
        for factor in (D("0.1"), D("0.3333333333"), D(3), D(1000)):
            out = adjust_bar(raw, factor, revision=1, observed_at_ns=T0)
            assert out.low <= out.open <= out.high and out.low <= out.close <= out.high

    def test_a_factor_of_one_changes_no_number(self) -> None:
        raw = make_bar(T0 + MIN)
        out = adjust_bar(raw, D(1), revision=1, observed_at_ns=T0)
        assert (out.open, out.high, out.low, out.close, out.volume, out.vwap) == (
            raw.open,
            raw.high,
            raw.low,
            raw.close,
            raw.volume,
            raw.vwap,
        )
