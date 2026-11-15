"""Session calendars and DST behaviour (M4.25, M4.43-M4.44, M4.105-M4.106).

The day list is SYNTHETIC test data (which days trade is a source's job, never derived here); it
is chosen to straddle the 2026 U.S. DST transitions (Mar 8, Nov 1) and to include an early close.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest

from tests.unit.marketdata.test_canonical_models import INSTRUMENT, _trade
from trading_platform.instruments.parsers.common import SchemaMismatchError
from trading_platform.marketdata.calendar import (
    ContinuousCalendar,
    SessionCalendar,
    SessionRow,
    local_to_utc,
    parse_alpaca_calendar,
    render_local,
    utc_day_start_ns,
)
from trading_platform.marketdata.enums import MarketDataQuality, SessionKind
from trading_platform.marketdata.freshness import (
    ConnectionState,
    DataFreshness,
    FreshnessInput,
    MarketState,
    compute_freshness,
)
from trading_platform.marketdata.livebars import TickBarBuilder
from trading_platform.marketdata.models import NS_PER_SECOND

S = NS_PER_SECOND


def ns(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=UTC).timestamp()) * S


def _day(iso: str, open_: str = "09:30", close: str = "16:00") -> dict[str, str]:
    return {
        "date": iso,
        "open": open_,
        "close": close,
        "session_open": "0400",
        "session_close": "2000",
    }


DAYS = [
    _day("2026-03-06"),  # Friday, standard time
    _day("2026-03-09"),  # Monday, after the spring transition (Sunday Mar 8)
    _day("2026-10-30"),  # Friday, daylight time
    _day("2026-11-02"),  # Monday, after the fall transition (Sunday Nov 1)
    _day("2026-11-27", close="13:00"),  # an early close
]


@pytest.fixture
def calendar() -> SessionCalendar:
    result = parse_alpaca_calendar(json.dumps(DAYS).encode())
    assert result.unparsable == 0
    return SessionCalendar(result.records, known_from=date(2026, 3, 1), known_to=date(2026, 12, 1))


# -- parsing / DST ----------------------------------------------------------------------------
def test_new_york_open_moves_by_an_hour_across_the_spring_transition() -> None:
    rows = {
        r.session_date: r
        for r in parse_alpaca_calendar(json.dumps(DAYS).encode()).records
        if r.session_kind is SessionKind.REGULAR
    }
    assert rows[date(2026, 3, 6)].open_at == datetime(2026, 3, 6, 14, 30, tzinfo=UTC)  # EST, UTC-5
    assert rows[date(2026, 3, 9)].open_at == datetime(2026, 3, 9, 13, 30, tzinfo=UTC)  # EDT, UTC-4


def test_new_york_open_moves_back_across_the_fall_transition() -> None:
    rows = {
        r.session_date: r
        for r in parse_alpaca_calendar(json.dumps(DAYS).encode()).records
        if r.session_kind is SessionKind.REGULAR
    }
    assert rows[date(2026, 10, 30)].open_at == datetime(2026, 10, 30, 13, 30, tzinfo=UTC)  # EDT
    assert rows[date(2026, 11, 2)].open_at == datetime(2026, 11, 2, 14, 30, tzinfo=UTC)  # EST
    assert rows[date(2026, 11, 2)].close_at == datetime(2026, 11, 2, 21, 0, tzinfo=UTC)


def test_regular_and_extended_sessions_are_separate_rows_and_early_close_is_honoured() -> None:
    rows = [
        r
        for r in parse_alpaca_calendar(json.dumps(DAYS).encode()).records
        if r.session_date == date(2026, 11, 27)
    ]
    by_kind = {r.session_kind: r for r in rows}
    assert by_kind[SessionKind.REGULAR].close_at == datetime(
        2026, 11, 27, 18, 0, tzinfo=UTC
    )  # 13:00 EST
    assert by_kind[SessionKind.PREMARKET].open_at == datetime(
        2026, 11, 27, 9, 0, tzinfo=UTC
    )  # 04:00 EST
    assert by_kind[SessionKind.AFTERMARKET].close_at == datetime(
        2026, 11, 28, 1, 0, tzinfo=UTC
    )  # 20:00 EST
    assert by_kind[SessionKind.AFTERMARKET].open_at == by_kind[SessionKind.REGULAR].close_at


def test_calendar_parsing_rejects_garbage_and_counts_bad_days() -> None:
    with pytest.raises(SchemaMismatchError):
        parse_alpaca_calendar(b'{"not": "a list"}')
    result = parse_alpaca_calendar(
        json.dumps(
            [
                DAYS[0],
                {"date": "2026-03-10"},
                {"date": "2026-03-11", "open": "9:3", "close": "16:00"},
            ]
        ).encode()
    )
    assert (
        result.unparsable == 2 and len(result.records) == 3
    )  # regular + pre + after of the good day


def test_a_reversed_session_is_refused() -> None:
    with pytest.raises(ValueError):
        SessionRow(
            "X",
            date(2026, 3, 6),
            SessionKind.REGULAR,
            datetime(2026, 3, 6, 15, tzinfo=UTC),
            datetime(2026, 3, 6, 14, tzinfo=UTC),
        )
    with pytest.raises(ValueError):
        SessionRow(
            "X",
            date(2026, 3, 6),
            SessionKind.REGULAR,
            datetime(2026, 3, 6, 15),
            datetime(2026, 3, 6, 16),
        )


# -- state / kind -----------------------------------------------------------------------------
def test_state_and_kind_follow_the_stored_sessions(calendar: SessionCalendar) -> None:
    monday_open = ns(2026, 3, 9, 13, 30)
    assert calendar.state_at(monday_open) is MarketState.OPEN
    assert calendar.state_at(monday_open - 1) is MarketState.PREMARKET  # half-open: 13:29:59.999...
    assert calendar.kind_at(monday_open - 60 * S) is SessionKind.PREMARKET
    assert calendar.state_at(ns(2026, 3, 9, 20, 0)) is MarketState.AFTERMARKET  # 16:00 EDT
    assert (
        calendar.state_at(ns(2026, 3, 10, 0, 0)) is MarketState.CLOSED
    )  # 20:00 EDT close, no more rows


def test_a_day_without_a_row_is_closed_inside_the_known_range_and_unknown_outside_it(
    calendar: SessionCalendar,
) -> None:
    assert calendar.state_at(ns(2026, 3, 7, 15, 0)) is MarketState.CLOSED  # Saturday, no row
    assert calendar.state_at(ns(2025, 12, 25, 15, 0)) is MarketState.UNKNOWN  # before the range
    assert calendar.state_at(ns(2027, 3, 1, 15, 0)) is MarketState.UNKNOWN  # beyond the range
    assert calendar.kind_at(ns(2026, 3, 7, 15, 0)) is SessionKind.UNKNOWN


def test_last_regular_close(calendar: SessionCalendar) -> None:
    assert calendar.last_close_ns(ns(2026, 3, 9, 15, 0)) == ns(2026, 3, 6, 21, 0)  # Friday close
    assert calendar.last_close_ns(ns(2026, 3, 9, 21, 0)) == ns(2026, 3, 9, 20, 0)
    assert calendar.last_close_ns(ns(2026, 1, 1)) is None


# -- expected buckets -------------------------------------------------------------------------
def test_expected_minutes_cover_only_whole_bars_inside_the_regular_session(
    calendar: SessionCalendar,
) -> None:
    starts = calendar.expected_starts(ns(2026, 3, 9, 0, 0), ns(2026, 3, 10, 0, 0), 60)
    assert len(starts) == 390  # 09:30-16:00
    assert starts[0] == ns(2026, 3, 9, 13, 30) and starts[-1] == ns(2026, 3, 9, 19, 59)


def test_the_same_session_has_the_same_length_on_both_sides_of_a_transition(
    calendar: SessionCalendar,
) -> None:
    before = calendar.expected_starts(ns(2026, 3, 6, 0, 0), ns(2026, 3, 7, 0, 0), 60)
    after = calendar.expected_starts(ns(2026, 3, 9, 0, 0), ns(2026, 3, 10, 0, 0), 60)
    assert len(before) == len(after) == 390 and before[0] == ns(2026, 3, 6, 14, 30)


def test_early_close_shortens_the_expected_buckets_and_extended_kinds_add_more(
    calendar: SessionCalendar,
) -> None:
    day = (ns(2026, 11, 27, 0, 0), ns(2026, 11, 28, 6, 0))
    assert len(calendar.expected_starts(*day, 60)) == 210  # 09:30-13:00
    extended = calendar.expected_starts(
        *day, 60, frozenset({SessionKind.REGULAR, SessionKind.PREMARKET, SessionKind.AFTERMARKET})
    )
    assert len(extended) == 16 * 60  # 04:00-20:00 in one continuous stretch


def test_holidays_and_weekends_have_no_expected_buckets(calendar: SessionCalendar) -> None:
    assert calendar.expected_starts(ns(2026, 3, 7, 0, 0), ns(2026, 3, 9, 0, 0), 60) == []


def test_timeframes_align_to_their_grid_and_partial_buckets_are_excluded(
    calendar: SessionCalendar,
) -> None:
    starts = calendar.expected_starts(ns(2026, 11, 27, 0, 0), ns(2026, 11, 28, 0, 0), 900)  # 15m
    assert starts[0] == ns(2026, 11, 27, 14, 30) and starts[-1] == ns(2026, 11, 27, 17, 45)
    assert all(s % (900 * S) == 0 for s in starts)


# -- crypto / other zones ---------------------------------------------------------------------
def test_crypto_is_continuous_across_a_us_dst_day_and_the_daily_boundary_is_utc_midnight() -> None:
    crypto = ContinuousCalendar()
    starts = crypto.expected_starts(ns(2026, 3, 8, 0, 0), ns(2026, 3, 9, 0, 0), 60)
    assert len(starts) == 24 * 60  # a 23-hour US day is still 24 UTC hours of crypto
    assert crypto.state_at(ns(2026, 3, 8, 7, 0)) is MarketState.CONTINUOUS
    assert crypto.kind_at(0) is SessionKind.CONTINUOUS_24_7 and crypto.last_close_ns(10**18) is None
    assert utc_day_start_ns(datetime(2026, 3, 8, 23, 59, 59, tzinfo=UTC)) == ns(2026, 3, 8, 0, 0)
    assert crypto.expected_starts(5, 10, 60) == []


def test_bist_uses_europe_istanbul_and_is_configured_not_hard_coded() -> None:
    # Istanbul has been UTC+3 all year since 2016: 10:00 local is 07:00 UTC in summer AND winter.
    assert local_to_utc(
        date(2026, 7, 1), __import__("datetime").time(10, 0), "Europe/Istanbul"
    ) == datetime(2026, 7, 1, 7, 0, tzinfo=UTC)
    assert local_to_utc(
        date(2026, 1, 5), __import__("datetime").time(10, 0), "Europe/Istanbul"
    ) == datetime(2026, 1, 5, 7, 0, tzinfo=UTC)
    rows = parse_alpaca_calendar(
        json.dumps([{"date": "2026-01-05", "open": "10:00", "close": "18:00"}]).encode(),
        zone="Europe/Istanbul",
        venue_group="BIST",
    ).records
    assert len(rows) == 1 and rows[0].venue_group == "BIST"  # the same generic engine, other data


def test_ecb_style_local_rendering_shifts_with_cet_and_cest_but_the_stored_instant_does_not() -> (
    None
):
    winter, summer = ns(2026, 1, 15, 15, 0), ns(2026, 7, 15, 14, 0)  # 16:00 CET / 16:00 CEST
    assert render_local(winter, "Europe/Berlin").startswith("2026-01-15T16:00:00+01:00")
    assert render_local(summer, "Europe/Berlin").startswith("2026-07-15T16:00:00+02:00")


# -- integration with the other M4 pieces -----------------------------------------------------
def test_the_calendar_classifies_live_bars_instead_of_leaving_them_unknown(
    calendar: SessionCalendar,
) -> None:
    builder = TickBarBuilder(INSTRUMENT, session_of=calendar.session_classifier())
    open_ns = ns(2026, 3, 9, 13, 30)
    trade = _trade(
        event_time_ns=open_ns + 5 * S, received_at_ns=open_ns + 6 * S, provider_trade_id="a"
    )
    (bar,) = builder.add(trade, now_ns=open_ns + 7 * S)
    assert bar.session_kind is SessionKind.REGULAR
    (pre,) = TickBarBuilder(INSTRUMENT, session_of=calendar.session_classifier()).add(
        _trade(
            event_time_ns=open_ns - 120 * S, received_at_ns=open_ns - 119 * S, provider_trade_id="b"
        ),
        now_ns=open_ns,
    )
    assert pre.session_kind is SessionKind.PREMARKET


def test_a_closed_weekend_market_is_not_an_outage_when_the_data_reaches_friday_close(
    calendar: SessionCalendar,
) -> None:
    saturday = ns(2026, 3, 7, 15, 0)
    friday_close = calendar.last_close_ns(saturday)
    assert friday_close == ns(2026, 3, 6, 21, 0)

    def freshness(last_event: int) -> DataFreshness:
        return compute_freshness(
            FreshnessInput(
                now_ns=saturday,
                last_event_ns=last_event,
                quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
                market_state=calendar.state_at(saturday),
                connection=ConnectionState.CONNECTED,
                last_session_close_ns=friday_close,
            )
        ).freshness

    assert freshness(friday_close - 30 * S) is DataFreshness.NEAR_LIVE  # the tail is there
    assert freshness(friday_close - 3 * 3600 * S) is DataFreshness.STALE  # the tail is missing
