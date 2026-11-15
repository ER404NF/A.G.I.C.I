"""Derived bars, dedup/corrections and gap detection (M4.46-M4.50, M4.89)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from tests.unit.marketdata.test_canonical_models import INSTRUMENT, MIN, T0, _trade, make_bar
from trading_platform.marketdata.aggregation import (
    AggregationError,
    bucket_start_ns,
    derive_bars,
)
from trading_platform.marketdata.dedup import (
    affected_bucket_starts,
    latest_bar_revisions,
    resolve_trades,
    trade_dedup_key,
)
from trading_platform.marketdata.enums import (
    BarSettlementState,
    GapReason,
    MarketDataQuality,
    SessionKind,
    TradeStatus,
)
from trading_platform.marketdata.gaps import (
    Explanation,
    continuous_expected_starts,
    detect_gaps,
)
from trading_platform.marketdata.models import NS_PER_SECOND

FIVE_MIN_START = T0 - (T0 % (300 * NS_PER_SECOND))  # an aligned 5m boundary


def minute_bars(count: int = 5, start: int = FIVE_MIN_START, **kw: object) -> list:  # type: ignore[type-arg]
    bars = []
    for i in range(count):
        bars.append(
            make_bar(
                start + i * MIN,
                open=Decimal(10 + i),
                high=Decimal(20 + i),
                low=Decimal(1 + i),
                close=Decimal(11 + i),
                volume=Decimal(100),
                vwap=Decimal(10 + i),
                trade_count=2,
                **kw,
            )
        )
    return bars


def test_five_one_minute_bars_make_one_correct_five_minute_bar() -> None:
    result = derive_bars(minute_bars(), 300, now_ns=T0)
    assert len(result.bars) == 1 and not result.skipped_buckets
    bar = result.bars[0]
    assert (bar.open, bar.close) == (Decimal(10), Decimal(15))  # first open, last close
    assert (bar.high, bar.low) == (Decimal(24), Decimal(1))  # extremes
    assert bar.volume == 500 and bar.trade_count == 10
    assert bar.vwap == Decimal(12)  # equal volumes: mean of 10..14
    assert bar.bar_end_ns - bar.bar_start_ns == 300 * NS_PER_SECOND
    assert bar.quality is MarketDataQuality.DERIVED_LOCAL
    assert bar.aggregation_origin.value == "DERIVED_LOCAL"


def test_a_partly_covered_bucket_is_reported_never_filled() -> None:
    bars = minute_bars(5)
    del bars[2]  # a missing minute
    result = derive_bars(bars, 300, now_ns=T0)
    assert result.bars == [] and result.skipped_buckets == [FIVE_MIN_START]
    relaxed = derive_bars(bars, 300, now_ns=T0, min_coverage=Decimal("0.8"))
    assert len(relaxed.bars) == 1 and relaxed.bars[0].volume == 400  # sum of what exists only


def test_buckets_are_half_open_and_split_across_boundaries() -> None:
    bars = minute_bars(10)
    result = derive_bars(bars, 300, now_ns=T0)
    assert [b.bar_start_ns for b in result.bars] == [FIVE_MIN_START, FIVE_MIN_START + 5 * MIN]
    assert bucket_start_ns(FIVE_MIN_START + 5 * MIN - 1, 300) == FIVE_MIN_START
    assert bucket_start_ns(FIVE_MIN_START + 5 * MIN, 300) == FIVE_MIN_START + 5 * MIN


def test_zero_volume_or_missing_vwap_gives_no_vwap_and_missing_counts_give_none() -> None:
    zero = [replace(b, volume=Decimal(0)) for b in minute_bars()]
    assert derive_bars(zero, 300, now_ns=T0).bars[0].vwap is None
    no_vwap = [replace(b, vwap=None) for b in minute_bars()]
    assert derive_bars(no_vwap, 300, now_ns=T0).bars[0].vwap is None
    no_count = minute_bars()
    no_count[1] = replace(no_count[1], trade_count=None)
    assert derive_bars(no_count, 300, now_ns=T0).bars[0].trade_count is None


def test_a_derived_bar_is_only_as_settled_as_its_least_settled_input() -> None:
    bars = minute_bars()
    bars[4] = replace(bars[4], settlement_state=BarSettlementState.PROVISIONAL)
    assert (
        derive_bars(bars, 300, now_ns=T0).bars[0].settlement_state is BarSettlementState.PROVISIONAL
    )
    assert (
        derive_bars(minute_bars(), 300, now_ns=T0).bars[0].settlement_state
        is BarSettlementState.SETTLED_BY_POLICY
    )


def test_mixed_sessions_have_no_single_session_kind() -> None:
    bars = minute_bars()
    bars[0] = replace(bars[0], session_kind=SessionKind.PREMARKET)
    assert derive_bars(bars, 300, now_ns=T0).bars[0].session_kind is SessionKind.UNKNOWN
    assert derive_bars(minute_bars(), 300, now_ns=T0).bars[0].session_kind is SessionKind.REGULAR


def test_aggregation_refuses_mixed_series_duplicates_and_bad_timeframes() -> None:
    with pytest.raises(AggregationError, match="different series"):
        derive_bars(
            [*minute_bars(2), *minute_bars(2, start=FIVE_MIN_START + 2 * MIN, feed_id="sip")],
            300,
            now_ns=T0,
        )
    with pytest.raises(AggregationError, match="duplicate"):
        derive_bars([*minute_bars(2), make_bar(FIVE_MIN_START)], 300, now_ns=T0)
    with pytest.raises(AggregationError, match="cannot derive"):
        derive_bars(minute_bars(), 420, now_ns=T0)
    with pytest.raises(AggregationError, match="only 1m"):
        derive_bars(
            [
                make_bar(
                    FIVE_MIN_START,
                    timeframe_seconds=300,
                    bar_end_ns=FIVE_MIN_START + 300 * NS_PER_SECOND,
                )
            ],
            900,
            now_ns=T0,
        )
    assert derive_bars([], 300, now_ns=T0).bars == []


def test_equal_bars_derive_identically_twice() -> None:
    assert (
        derive_bars(minute_bars(), 300, now_ns=T0).bars
        == derive_bars(minute_bars(), 300, now_ns=T0).bars
    )


# -- dedup ------------------------------------------------------------------------------------
def test_trades_with_an_id_dedupe_on_the_id_and_ignore_receive_time() -> None:
    a, b = _trade(), _trade(received_at_ns=T0 + 999, normalized_at_ns=T0 + 1000)
    assert trade_dedup_key(a) == trade_dedup_key(b)
    resolved = resolve_trades([a, b, _trade(provider_trade_id="t2", event_time_ns=T0 + 5)])
    assert len(resolved.trades) == 2 and resolved.duplicates == 1


def test_trades_without_an_id_use_a_stable_hash_of_their_content() -> None:
    a = _trade(provider_trade_id=None)
    same = _trade(provider_trade_id=None, received_at_ns=T0 + 77)
    other_size = _trade(provider_trade_id=None, size=Decimal("4"))
    assert trade_dedup_key(a) == trade_dedup_key(same) != trade_dedup_key(other_size)
    assert trade_dedup_key(
        _trade(provider_trade_id=None, price=Decimal("10.50"))
    ) == trade_dedup_key(a)
    assert len(resolve_trades([a, same, other_size]).trades) == 2


def test_a_cancel_removes_the_trade_and_flags_the_bucket_for_rebuild() -> None:
    original = _trade(event_time_ns=T0 + 10 * NS_PER_SECOND)
    cancel = _trade(
        provider_trade_id="c1",
        status=TradeStatus.CANCELED,
        correction_of_provider_trade_id="t1",
        event_time_ns=T0 + 40 * NS_PER_SECOND,
    )
    resolved = resolve_trades([original, cancel])
    assert resolved.trades == []
    assert affected_bucket_starts(resolved.affected_event_ns, 60) == [T0]


def test_a_correction_replaces_its_original_and_replaying_is_idempotent() -> None:
    original = _trade(price=Decimal("10"))
    correction = _trade(
        provider_trade_id="t1c",
        status=TradeStatus.CORRECTED,
        correction_of_provider_trade_id="t1",
        price=Decimal("10.25"),
        event_time_ns=T0 + 1,
    )
    once = resolve_trades([original, correction])
    assert [t.price for t in once.trades] == [Decimal("10.25")]
    twice = resolve_trades([original, correction, original, correction])
    assert [t.price for t in twice.trades] == [Decimal("10.25")]


def test_a_cancel_for_an_unknown_trade_is_harmless() -> None:
    cancel = _trade(
        provider_trade_id="c9", status=TradeStatus.ERROR, correction_of_provider_trade_id="zz"
    )
    assert resolve_trades([cancel]).trades == []


def test_the_highest_bar_revision_wins_even_when_it_arrives_first() -> None:
    v1, v2, v3 = (
        make_bar(),
        make_bar(revision=2, close=Decimal("11.5"), high=Decimal("12")),
        make_bar(revision=3, close=Decimal(10)),
    )
    for arrival in ([v1, v2, v3], [v3, v2, v1], [v2, v3, v1]):
        latest = latest_bar_revisions(arrival)
        assert [b.revision for b in latest.values()] == [3]
    other_minute = make_bar(T0 + MIN)
    assert len(latest_bar_revisions([v1, other_minute])) == 2


# -- gaps -------------------------------------------------------------------------------------
def test_missing_buckets_merge_into_runs_with_an_unknown_reason_by_default() -> None:
    expected = continuous_expected_starts(T0, T0 + 10 * MIN, 60)
    present = [T0 + i * MIN for i in (0, 1, 5, 9)]
    gaps = detect_gaps(expected, present, 60)
    assert [(g.start_ns, g.end_ns, g.missing_buckets) for g in gaps] == [
        (T0 + 2 * MIN, T0 + 5 * MIN, 3),
        (T0 + 6 * MIN, T0 + 9 * MIN, 3),
    ]
    assert {g.reason for g in gaps} == {GapReason.UNKNOWN}


def test_a_complete_series_has_no_gaps_and_nothing_is_forward_filled() -> None:
    expected = continuous_expected_starts(T0, T0 + 5 * MIN, 60)
    assert detect_gaps(expected, expected, 60) == []
    everything_missing = detect_gaps(expected, [], 60)
    assert [(g.missing_buckets) for g in everything_missing] == [5]


def test_closed_periods_are_simply_not_expected_so_they_are_not_gaps() -> None:
    session_one = [T0, T0 + MIN]
    session_two = [T0 + 600 * MIN, T0 + 601 * MIN]  # the calendar's next session
    gaps = detect_gaps(session_one + session_two, [T0, T0 + 601 * MIN], 60)
    assert [(g.start_ns, g.missing_buckets) for g in gaps] == [(T0 + MIN, 1), (T0 + 600 * MIN, 1)]


def test_independent_facts_explain_a_gap() -> None:
    expected = continuous_expected_starts(T0, T0 + 6 * MIN, 60)
    gaps = detect_gaps(
        expected,
        [T0, T0 + 5 * MIN],
        60,
        explanations=[Explanation(T0 + 2 * MIN, T0 + 3 * MIN, GapReason.WS_DISCONNECT)],
    )
    assert [g.reason for g in gaps] == [GapReason.WS_DISCONNECT]


def test_continuous_expected_starts_require_alignment() -> None:
    with pytest.raises(ValueError):
        continuous_expected_starts(T0 + 1, T0 + MIN, 60)
    assert INSTRUMENT is not None
