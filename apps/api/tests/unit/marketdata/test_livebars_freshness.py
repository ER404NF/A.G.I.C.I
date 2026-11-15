"""Tick -> 1m bars and freshness classification (M4.11-M4.14, M4.24, M4.73-M4.74, M4.113-M4.114)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from tests.unit.marketdata.test_canonical_models import INSTRUMENT, MIN, T0, _trade
from trading_platform.marketdata.enums import (
    AggregationOrigin,
    BarSettlementState,
    MarketDataQuality,
    SessionKind,
    TradeStatus,
)
from trading_platform.marketdata.freshness import (
    ConnectionState,
    DataFreshness,
    FreshnessInput,
    FreshnessPolicy,
    MarketState,
    compute_freshness,
    freshness_label,
)
from trading_platform.marketdata.livebars import (
    TickBarBuilder,
    build_bars_from_trades,
    continuous_session,
)
from trading_platform.marketdata.models import NS_PER_SECOND

S = NS_PER_SECOND


def trade(second: float, price: str, size: str = "1", trade_id: str | None = None, **kw: object):  # type: ignore[no-untyped-def]
    ns = T0 + int(second * S)
    return _trade(
        provider_trade_id=trade_id or f"t{second}-{price}",
        price=Decimal(price),
        size=Decimal(size),
        event_time_ns=ns,
        received_at_ns=ns + 1000,
        normalized_at_ns=ns + 2000,
        **kw,
    )


# -- pure builder -----------------------------------------------------------------------------
def test_trades_become_a_half_open_ohlcv_bar_with_vwap_and_count() -> None:
    trades = [
        trade(1, "10", "2"),
        trade(20, "12", "1"),
        trade(59.9, "9", "1"),
        trade(30, "11", "4"),
    ]
    (bar,) = build_bars_from_trades(trades, 60, now_ns=T0 + 5 * MIN)
    assert (bar.open, bar.high, bar.low, bar.close) == (10, 12, 9, 9)  # ordered by event time
    assert bar.volume == 8 and bar.trade_count == 4
    assert bar.vwap == (Decimal(20) + 12 + 9 + 44) / 8
    assert (bar.bar_start_ns, bar.bar_end_ns) == (T0, T0 + MIN)
    assert bar.aggregation_origin is AggregationOrigin.LIVE_AGGREGATED
    assert bar.quality is MarketDataQuality.DERIVED_LOCAL  # never labeled as the provider's candle
    assert bar.session_kind is SessionKind.UNKNOWN  # no calendar: never claims REGULAR


def test_a_trade_exactly_on_the_boundary_belongs_to_the_next_bar() -> None:
    bars = build_bars_from_trades([trade(59.999, "10"), trade(60, "11")], 60, now_ns=T0 + 5 * MIN)
    assert [(b.bar_start_ns, b.close) for b in bars] == [(T0, 10), (T0 + MIN, 11)]


def test_empty_minutes_make_no_bar_and_bad_statuses_are_ignored() -> None:
    bars = build_bars_from_trades(
        [trade(1, "10"), trade(300, "11"), trade(5, "99", status=TradeStatus.CANCELED)],
        60,
        now_ns=T0 + 10 * MIN,
        session_of=continuous_session,
    )
    assert [b.bar_start_ns for b in bars] == [T0, T0 + 5 * MIN]  # minutes 1-4 absent, not filled
    assert bars[0].session_kind is SessionKind.CONTINUOUS_24_7 and bars[0].high == 10


def test_zero_volume_trades_still_form_a_bar_without_a_vwap() -> None:
    (bar,) = build_bars_from_trades([trade(1, "10", "0")], 60, now_ns=T0 + 5 * MIN)
    assert bar.volume == 0 and bar.vwap is None and bar.trade_count == 1


# -- live builder -----------------------------------------------------------------------------
def test_a_live_bar_grows_with_each_trade_and_only_changed_bars_are_returned() -> None:
    builder = TickBarBuilder(INSTRUMENT)
    first = builder.add(trade(1, "10"), now_ns=T0 + 2 * S)
    assert [(b.close, b.revision, b.settlement_state) for b in first] == [
        (10, 1, BarSettlementState.PROVISIONAL)
    ]
    second = builder.add(trade(10, "12"), now_ns=T0 + 11 * S)
    assert [(b.high, b.close, b.revision) for b in second] == [(12, 12, 2)]
    assert builder.add(trade(10, "12"), now_ns=T0 + 12 * S) == []  # a duplicate changes nothing
    assert len(builder.current()) == 1 and builder.current()[0].revision == 2


def test_a_new_minute_starts_a_new_bar_and_settling_is_by_policy() -> None:
    builder = TickBarBuilder(INSTRUMENT)
    builder.add(trade(1, "10"), now_ns=T0 + 2 * S)
    builder.add(trade(61, "11"), now_ns=T0 + 62 * S)
    assert [b.bar_start_ns for b in builder.current()] == [T0, T0 + MIN]
    assert builder.settle(T0 + MIN + 89 * S) == []  # 89s after the first bar ended: not yet
    settled = builder.settle(T0 + MIN + 90 * S)
    assert [b.settlement_state for b in settled] == [BarSettlementState.SETTLED_BY_POLICY]
    assert settled[0].revision == 1  # settling is not a revision
    assert builder.settle(T0 + 10 * MIN)[0].bar_start_ns == T0 + MIN  # the second bar settles later


def test_a_late_trade_after_settlement_revises_the_bar_visibly() -> None:
    builder = TickBarBuilder(INSTRUMENT)
    builder.add(trade(1, "10"), now_ns=T0 + 2 * S)
    builder.settle(T0 + 3 * MIN)
    (revised,) = builder.add(trade(30, "13", trade_id="late"), now_ns=T0 + 4 * MIN)
    assert revised.revision == 2 and revised.high == 13
    assert revised.settlement_state is BarSettlementState.REVISED_AFTER_SETTLEMENT


def test_a_cancel_removes_the_trade_and_rebuilds_the_bar() -> None:
    builder = TickBarBuilder(INSTRUMENT)
    builder.add(trade(1, "10", trade_id="a"), now_ns=T0 + 2 * S)
    builder.add(trade(5, "50", trade_id="bad"), now_ns=T0 + 6 * S)
    assert builder.current()[0].high == 50
    cancel = trade(
        9, "50", trade_id="c1", status=TradeStatus.CANCELED, correction_of_provider_trade_id="bad"
    )
    (rebuilt,) = builder.add(cancel, now_ns=T0 + 10 * S)
    assert rebuilt.high == 10 and rebuilt.trade_count == 1 and rebuilt.revision == 3


def test_a_correction_in_a_later_minute_rebuilds_the_original_minutes_bar() -> None:
    builder = TickBarBuilder(INSTRUMENT)
    builder.add(trade(30, "10", trade_id="orig"), now_ns=T0 + 31 * S)
    correction = trade(
        75,
        "10.5",
        trade_id="fix",
        status=TradeStatus.CORRECTED,
        correction_of_provider_trade_id="orig",
    )
    changed = builder.add(correction, now_ns=T0 + 76 * S)
    by_start = {b.bar_start_ns: b for b in changed}
    assert T0 in by_start or T0 + MIN in by_start
    current = {b.bar_start_ns: b for b in builder.current()}
    assert T0 not in current  # the original trade is gone from the first minute
    assert current[T0 + MIN].close == Decimal("10.5")  # and lives on, corrected, where it now sits


def test_cancelling_the_only_trade_removes_the_bar_and_foreign_trades_are_refused() -> None:
    builder = TickBarBuilder(INSTRUMENT)
    builder.add(trade(1, "10", trade_id="only"), now_ns=T0 + 2 * S)
    builder.add(
        trade(
            2, "10", trade_id="c", status=TradeStatus.ERROR, correction_of_provider_trade_id="only"
        ),
        now_ns=T0 + 3 * S,
    )
    assert builder.current() == []
    other = _trade(instrument_id=__import__("uuid").UUID(int=99))
    with pytest.raises(ValueError, match="different instrument"):
        builder.add(other, now_ns=T0)


# -- freshness --------------------------------------------------------------------------------
NOW = T0 + 3600 * S


def fresh(
    last_age: float | None,
    *,
    quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
    market=MarketState.OPEN,  # type: ignore[no-untyped-def]
    conn=ConnectionState.CONNECTED,
    **kw,
):
    last = None if last_age is None else NOW - int(last_age * S)
    return compute_freshness(
        FreshnessInput(
            now_ns=NOW,
            last_event_ns=last,
            quality=quality,
            market_state=market,
            connection=conn,
            **kw,
        )
    )


def test_no_value_is_unknown_and_never_zero() -> None:
    result = fresh(None)
    assert result.freshness is DataFreshness.UNKNOWN and result.age_seconds is None


def test_an_open_connected_market_is_live_then_near_live_then_stale() -> None:
    assert fresh(2).freshness is DataFreshness.LIVE
    assert fresh(60).freshness is DataFreshness.NEAR_LIVE
    assert fresh(600).freshness is DataFreshness.STALE
    assert fresh(0).age_seconds == 0.0


def test_an_impaired_connection_caps_live_and_a_down_connection_is_offline() -> None:
    for state in (
        ConnectionState.RECONNECTING,
        ConnectionState.DEGRADED,
        ConnectionState.RATE_LIMITED,
    ):
        assert fresh(2, conn=state).freshness is DataFreshness.NEAR_LIVE
    for state in (
        ConnectionState.DISCONNECTED,
        ConnectionState.AUTH_FAILED,
        ConnectionState.DISABLED,
    ):
        assert fresh(2, conn=state).freshness is DataFreshness.OFFLINE
    assert (
        fresh(2, conn=ConnectionState.DISCONNECTED, streaming_source=False).freshness
        is not DataFreshness.OFFLINE
    )


def test_a_closed_market_is_not_an_outage_unless_the_tail_of_the_session_is_missing() -> None:
    close = NOW - 16 * 3600 * S
    reaches_close = fresh(16 * 3600 + 60, market=MarketState.CLOSED, last_session_close_ns=close)
    assert (
        reaches_close.freshness is DataFreshness.NEAR_LIVE
        and "last session" in reaches_close.reason
    )
    lost_tail = fresh(20 * 3600, market=MarketState.CLOSED, last_session_close_ns=close)
    assert lost_tail.freshness is DataFreshness.STALE
    assert (
        fresh(5 * 3600, market=MarketState.CLOSED).freshness is DataFreshness.UNKNOWN
    )  # close unknown
    # a closed market with a dead connection is still reported as offline
    assert (
        fresh(
            1,
            market=MarketState.CLOSED,
            conn=ConnectionState.DISCONNECTED,
            last_session_close_ns=close,
        ).freshness
        is DataFreshness.OFFLINE
    )


def test_unofficial_and_delayed_sources_are_delayed_not_live() -> None:
    assert (
        fresh(30, quality=MarketDataQuality.UNOFFICIAL_PERSONAL).freshness is DataFreshness.DELAYED
    )
    assert (
        fresh(30 * 60, quality=MarketDataQuality.UNOFFICIAL_PERSONAL).freshness
        is DataFreshness.STALE
    )
    assert (
        fresh(60, quality=MarketDataQuality.OFFICIAL_DELAYED_MANUAL).freshness
        is DataFreshness.DELAYED
    )


def test_official_reference_data_is_reference_daily_regardless_of_the_connection() -> None:
    result = fresh(
        30 * 3600,
        quality=MarketDataQuality.OFFICIAL_REFERENCE,
        market=MarketState.UNKNOWN,
        conn=ConnectionState.DISABLED,
        streaming_source=False,
    )
    assert result.freshness is DataFreshness.REFERENCE_DAILY
    overdue = fresh(10 * 24 * 3600, quality=MarketDataQuality.OFFICIAL_REFERENCE)
    assert overdue.freshness is DataFreshness.STALE


def test_an_unknown_market_state_is_not_guessed() -> None:
    assert fresh(2, market=MarketState.UNKNOWN).freshness is DataFreshness.UNKNOWN
    assert fresh(2, market=MarketState.CONTINUOUS).freshness is DataFreshness.LIVE  # crypto


def test_thresholds_are_configurable() -> None:
    policy = FreshnessPolicy(live_seconds=1, near_live_seconds=5)
    result = compute_freshness(
        FreshnessInput(
            NOW,
            NOW - 3 * S,
            MarketDataQuality.FREE_EXCHANGE_LIMITED,
            MarketState.OPEN,
            ConnectionState.CONNECTED,
        ),
        policy,
    )
    assert result.freshness is DataFreshness.NEAR_LIVE


def test_labels_name_the_source_and_never_share_one_generic_indicator() -> None:
    assert freshness_label(DataFreshness.LIVE, "IEX") == "LIVE · IEX"
    assert freshness_label(DataFreshness.DELAYED, "Yahoo") == "DELAYED · Yahoo"
    assert freshness_label(DataFreshness.REFERENCE_DAILY, "ECB") == "REFERENCE · ECB"
    assert (
        freshness_label(DataFreshness.REFERENCE_DAILY, "U.S. Treasury")
        == "REFERENCE · U.S. Treasury"
    )
    assert (
        freshness_label(DataFreshness.OFFLINE, "IEX", last_update="09:31")
        == "OFFLINE · last update 09:31"
    )
    assert freshness_label(DataFreshness.OFFLINE, "IEX") == "OFFLINE"
    assert (
        freshness_label(DataFreshness.STALE, "IEX", last_update="09:31")
        == "STALE · IEX · last update 09:31"
    )
    assert freshness_label(DataFreshness.NEAR_LIVE, "IEX") == "NEAR LIVE · IEX"
    assert freshness_label(DataFreshness.UNKNOWN, "IEX") == "NO DATA"
    labels = {freshness_label(f, "X") for f in DataFreshness}
    assert len(labels) == len(DataFreshness)
