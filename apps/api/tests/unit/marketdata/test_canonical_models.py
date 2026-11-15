"""Canonical bar/trade/quote invariants (M4.32-M4.39)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from uuid import UUID

import pytest

from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    BarSettlementState,
    MarketDataQuality,
    SessionKind,
    TradeStatus,
)
from trading_platform.marketdata.models import (
    NS_PER_SECOND,
    InvalidBarError,
    InvalidMarketDataError,
    MarketBar,
    MarketQuote,
    MarketTrade,
)
from trading_platform.marketdata.settlement import settlement_state

INSTRUMENT = UUID(int=1)
MIN = 60 * NS_PER_SECOND
T0 = 1_700_000_040 * NS_PER_SECOND  # aligned to a minute


def make_bar(start: int = T0, **kw: object) -> MarketBar:
    base: dict[str, object] = {
        "instrument_id": INSTRUMENT,
        "provider_id": "alpaca",
        "feed_id": "iex",
        "quality": MarketDataQuality.FREE_EXCHANGE_LIMITED,
        "timeframe_seconds": 60,
        "bar_start_ns": start,
        "bar_end_ns": start + MIN,
        "open": Decimal("10"),
        "high": Decimal("12"),
        "low": Decimal("9"),
        "close": Decimal("11"),
        "volume": Decimal("100"),
        "vwap": Decimal("10.5"),
        "trade_count": 5,
        "adjustment_mode": AdjustmentMode.RAW,
        "aggregation_origin": AggregationOrigin.PROVIDER_NATIVE,
        "session_kind": SessionKind.REGULAR,
        "revision": 1,
        "settlement_state": BarSettlementState.SETTLED_BY_POLICY,
        "received_at_ns": start + MIN,
        "last_observed_at_ns": start + MIN,
    }
    base.update(kw)
    return MarketBar(**base)  # type: ignore[arg-type]


def test_a_valid_bar_is_accepted_and_keeps_decimals_exact() -> None:
    bar = make_bar(open=Decimal("10.123456789012345678"))
    assert bar.open == Decimal("10.123456789012345678")
    assert isinstance(bar.bar_start_ns, int)


@pytest.mark.parametrize(
    "change",
    [
        {"high": Decimal("10.5"), "close": Decimal("11")},  # close above high
        {"low": Decimal("10.5")},  # open below low
        {"volume": Decimal("-1")},
        {"revision": 0},
        {"trade_count": -1},
        {"bar_end_ns": T0},  # start not before end
        {"bar_end_ns": T0 + 2 * MIN},  # span disagrees with the timeframe
        {"timeframe_seconds": 0},
        {"open": Decimal("NaN")},
        {"volume": Decimal("Infinity")},
        {"bar_start_ns": -1},
    ],
)
def test_invariant_violations_are_rejected_never_clamped(change: dict[str, object]) -> None:
    with pytest.raises(InvalidBarError):
        make_bar(**change)


def test_a_flat_zero_volume_bar_is_valid_and_a_daily_bar_may_span_a_dst_day() -> None:
    flat = make_bar(
        open=Decimal(5), high=Decimal(5), low=Decimal(5), close=Decimal(5), volume=Decimal(0)
    )
    assert flat.volume == 0
    day = make_bar(timeframe_seconds=86_400, bar_end_ns=T0 + 23 * 3600 * NS_PER_SECOND)
    assert day.timeframe_seconds == 86_400  # a 23-hour US spring-forward day


def test_the_logical_key_ignores_revision_and_observation_time() -> None:
    first, revised = make_bar(), make_bar(revision=2, last_observed_at_ns=T0 + 2 * MIN)
    assert first.logical_key == revised.logical_key
    assert first.logical_key != make_bar(feed_id="sip").logical_key
    assert first.logical_key != make_bar(adjustment_mode=AdjustmentMode.SPLIT_ADJUSTED).logical_key


def _trade(**kw: object) -> MarketTrade:
    base: dict[str, object] = {
        "instrument_id": INSTRUMENT,
        "provider_id": "alpaca",
        "feed_id": "iex",
        "quality": MarketDataQuality.FREE_EXCHANGE_LIMITED,
        "provider_trade_id": "t1",
        "provider_sequence": None,
        "venue_code": "V",
        "price": Decimal("10.5"),
        "size": Decimal("3"),
        "conditions": ("@",),
        "event_time_ns": T0,
        "received_at_ns": T0 + 5,
        "normalized_at_ns": T0 + 9,
        "status": TradeStatus.ACTIVE,
        "correction_of_provider_trade_id": None,
    }
    base.update(kw)
    return MarketTrade(**base)  # type: ignore[arg-type]


def test_a_trade_keeps_three_separate_clocks() -> None:
    trade = _trade()
    assert trade.event_time_ns < trade.received_at_ns < trade.normalized_at_ns


@pytest.mark.parametrize(
    "change",
    [
        {"price": Decimal(0)},
        {"price": Decimal("-1")},
        {"size": Decimal("-1")},
        {"price": Decimal("NaN")},
        {"event_time_ns": 1.5},
    ],
)
def test_bad_trades_are_rejected(change: dict[str, object]) -> None:
    with pytest.raises(InvalidMarketDataError):
        _trade(**change)


def test_a_crossed_quote_is_data_not_an_error_but_a_negative_price_is() -> None:
    def quote(**kw: object) -> MarketQuote:
        base: dict[str, object] = {
            "instrument_id": INSTRUMENT,
            "provider_id": "alpaca",
            "feed_id": "iex",
            "quality": MarketDataQuality.FREE_EXCHANGE_LIMITED,
            "bid_price": Decimal("10.2"),
            "bid_size": Decimal(1),
            "bid_venue": None,
            "ask_price": Decimal("10.1"),  # crossed
            "ask_size": Decimal(1),
            "ask_venue": None,
            "conditions": (),
            "provider_sequence": None,
            "event_time_ns": T0,
            "received_at_ns": T0,
            "normalized_at_ns": T0,
        }
        base.update(kw)
        return MarketQuote(**base)  # type: ignore[arg-type]

    assert quote().bid_price > quote().ask_price  # type: ignore[operator]
    assert quote(bid_price=None, bid_size=None).bid_price is None  # one-sided
    with pytest.raises(InvalidMarketDataError):
        quote(ask_price=Decimal("-1"))


def test_settlement_is_by_policy_and_a_late_revision_is_visible() -> None:
    end = T0 + MIN
    assert settlement_state(end, end + 89 * NS_PER_SECOND) is BarSettlementState.PROVISIONAL
    assert settlement_state(end, end + 90 * NS_PER_SECOND) is BarSettlementState.SETTLED_BY_POLICY
    assert (
        settlement_state(end, end + 300 * NS_PER_SECOND, revised_after_settlement=True)
        is BarSettlementState.REVISED_AFTER_SETTLEMENT
    )
    assert (
        settlement_state(end, end + 5 * NS_PER_SECOND, revised_after_settlement=True)
        is BarSettlementState.PROVISIONAL
    )
    assert replace(make_bar(), revision=2).revision == 2
