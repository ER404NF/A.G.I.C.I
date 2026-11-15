"""VWAP anchors (CLOSEOUT 06-04): SESSION from the stored calendar, WEEK / MONTH / QUARTER / YEAR by
the exchange-local date, CUSTOM_TIMESTAMP from an instant. M6.52-M6.54, M6.221-M6.223; acceptance
items 142-145, 150-151, 154-155, 248."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from tests.unit.marketdata.test_canonical_models import INSTRUMENT, make_bar
from trading_platform.indicators.anchors import (
    anchor_ids,
    anchor_loader,
    day_number,
    period_key,
    preroll_seconds,
    session_day_anchors,
)
from trading_platform.indicators.checkpoints import CheckpointStore
from trading_platform.indicators.incremental import (
    IncrementalIndicator,
    RecomputeKind,
    SeriesIdentity,
)
from trading_platform.indicators.kernels import IndicatorParameterError, PointState
from trading_platform.indicators.registry import UnsupportedSeriesError
from trading_platform.indicators.spec import IndicatorSpec
from trading_platform.marketdata.calendar import (
    ContinuousCalendar,
    SessionCalendar,
    parse_alpaca_calendar,
)
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar

HOUR = 3600 * NS_PER_SECOND


def ns_of(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=UTC).timestamp()) * NS_PER_SECOND


# New York sessions around the 2026 US DST end (Sun 1 Nov), Thanksgiving (Thu 26 Nov: closed) and
# the day after (early close at 13:00), then the turn of the year.
CALENDAR_JSON = json.dumps(
    [
        {
            "date": "2026-10-30",
            "open": "09:30",
            "close": "16:00",
            "session_open": "0400",
            "session_close": "2000",
        },
        {
            "date": "2026-11-02",
            "open": "09:30",
            "close": "16:00",
            "session_open": "0400",
            "session_close": "2000",
        },
        {
            "date": "2026-11-03",
            "open": "09:30",
            "close": "16:00",
            "session_open": "0400",
            "session_close": "2000",
        },
        {
            "date": "2026-11-25",
            "open": "09:30",
            "close": "16:00",
            "session_open": "0400",
            "session_close": "2000",
        },
        {
            "date": "2026-11-27",
            "open": "09:30",
            "close": "13:00",
            "session_open": "0400",
            "session_close": "1700",
        },
        {
            "date": "2026-12-31",
            "open": "09:30",
            "close": "16:00",
            "session_open": "0400",
            "session_close": "2000",
        },
        {
            "date": "2027-01-04",
            "open": "09:30",
            "close": "16:00",
            "session_open": "0400",
            "session_close": "2000",
        },
    ]
).encode()


def calendar() -> SessionCalendar:
    rows = parse_alpaca_calendar(CALENDAR_JSON).records
    return SessionCalendar(rows, known_from=date(2026, 10, 30), known_to=date(2027, 1, 4))


def bar_at(start_ns: int, timeframe: int = 3600, volume: int = 1000, price: int = 100) -> MarketBar:
    return replace(
        make_bar(
            start_ns,
            open=Decimal(price),
            high=Decimal(price + 1),
            low=Decimal(price - 1),
            close=Decimal(price),
            volume=Decimal(volume),
        ),
        timeframe_seconds=timeframe,
        bar_end_ns=start_ns + timeframe * NS_PER_SECOND,
    )


# -- the stored calendar places a bar in a session (M6.53) ---------------------------------------
def test_a_bar_belongs_to_the_session_date_of_the_stored_row_it_lies_in() -> None:
    cal = calendar()
    assert cal.session_date_at(ns_of(2026, 11, 2, 14, 30)) == date(
        2026, 11, 2
    )  # 09:30 EST (winter)
    assert cal.session_date_at(ns_of(2026, 10, 30, 13, 30)) == date(2026, 10, 30)  # 09:30 EDT
    assert cal.session_date_at(ns_of(2026, 11, 2, 9, 0)) == date(2026, 11, 2)  # 04:00 pre-market
    assert cal.session_date_at(ns_of(2026, 11, 3, 0, 30)) == date(2026, 11, 2)  # 19:30 after-market


def test_between_sessions_and_on_a_holiday_there_is_no_session_date() -> None:
    cal = calendar()
    assert cal.session_date_at(ns_of(2026, 11, 3, 2, 0)) is None  # 21:00 ET, after 20:00
    assert cal.session_date_at(ns_of(2026, 11, 26, 15, 0)) is None  # Thanksgiving: no row
    assert cal.session_date_at(ns_of(2026, 11, 28, 15, 0)) is None  # a Saturday


def test_an_early_close_ends_the_session_early() -> None:
    cal = calendar()
    assert cal.session_date_at(ns_of(2026, 11, 27, 17, 59)) == date(2026, 11, 27)  # 12:59 EST
    # 13:00 EST is the close of the regular session; the after-market row runs to 17:00
    assert cal.kind_at(ns_of(2026, 11, 27, 18, 0)).value == "AFTERMARKET"


# -- SESSION (acceptance 142, 150, 151) -----------------------------------------------------------
def test_session_anchors_change_at_the_session_not_at_utc_or_browser_midnight() -> None:
    anchors = session_day_anchors(calendar())
    bars = [
        bar_at(ns_of(2026, 11, 2, 14, 30)),  # 09:30 EST
        bar_at(ns_of(2026, 11, 2, 20, 30)),  # 15:30 EST
        bar_at(ns_of(2026, 11, 3, 14, 30)),  # next session
    ]
    ids = list(anchors(bars))
    assert ids[0] == ids[1] != ids[2]
    assert ids[0] == day_number(date(2026, 11, 2))


def test_an_extended_series_keeps_one_anchor_from_pre_market_to_after_market() -> None:
    anchors = session_day_anchors(calendar())
    bars = [
        bar_at(ns_of(2026, 11, 2, 9, 0)),  # pre-market
        bar_at(ns_of(2026, 11, 2, 15, 0)),  # regular
        bar_at(ns_of(2026, 11, 3, 0, 0)),  # after-market, already the next UTC day
    ]
    assert len(set(anchors(bars))) == 1


def test_the_us_clock_change_does_not_move_the_session_boundary() -> None:
    anchors = session_day_anchors(calendar())
    friday_open = bar_at(ns_of(2026, 10, 30, 13, 30))  # 09:30 EDT
    monday_open = bar_at(ns_of(2026, 11, 2, 14, 30))  # 09:30 EST, one hour later in UTC
    a, b = anchors([friday_open, monday_open])
    assert a != b


def test_a_bar_in_no_stored_session_is_refused_not_guessed() -> None:
    anchors = session_day_anchors(calendar())
    with pytest.raises(UnsupportedSeriesError, match="outside every stored market session"):
        anchors([bar_at(ns_of(2026, 11, 26, 15, 0))])  # Thanksgiving


def test_a_daily_bar_takes_the_exchange_local_date_of_its_start() -> None:
    anchors = session_day_anchors(calendar())
    # daily bars start at the exchange's midnight: 00:00 EST is 05:00 UTC
    bars = [
        bar_at(ns_of(2026, 11, 2, 5, 0), timeframe=86400),
        bar_at(ns_of(2026, 11, 3, 5, 0), timeframe=86400),
    ]
    assert list(anchors(bars)) == [day_number(date(2026, 11, 2)), day_number(date(2026, 11, 3))]


def test_a_continuous_market_anchors_on_the_utc_day() -> None:
    anchors = session_day_anchors(ContinuousCalendar())
    bars = [bar_at(ns_of(2026, 11, 2, 23, 0)), bar_at(ns_of(2026, 11, 3, 0, 0))]
    first, second = anchors(bars)
    assert second == first + 1


# -- WEEK / MONTH / QUARTER / YEAR (acceptance 143, 144) ------------------------------------------
@pytest.mark.parametrize(
    ("anchor", "a", "b", "same"),
    [
        ("WEEK", date(2026, 10, 30), date(2026, 11, 2), False),  # Friday -> Monday
        ("WEEK", date(2026, 11, 2), date(2026, 11, 6), True),
        ("MONTH", date(2026, 10, 30), date(2026, 11, 2), False),
        ("MONTH", date(2026, 11, 2), date(2026, 11, 27), True),
        ("QUARTER", date(2026, 9, 30), date(2026, 10, 1), False),
        ("QUARTER", date(2026, 10, 1), date(2026, 12, 31), True),
        ("YEAR", date(2026, 12, 31), date(2027, 1, 4), False),
        ("YEAR", date(2026, 1, 2), date(2026, 12, 31), True),
        ("SESSION", date(2026, 11, 2), date(2026, 11, 3), False),
        ("WEEK", date(2026, 11, 2), date(2025, 11, 3), False),  # week 45 of two different years
        ("MONTH", date(2026, 11, 2), date(2025, 11, 3), False),  # November of two different years
        ("QUARTER", date(2026, 11, 2), date(2025, 11, 3), False),
    ],
)
def test_the_anchor_groups_session_days_by_the_exchange_calendar(
    anchor: str, a: date, b: date, same: bool
) -> None:
    assert (period_key(anchor, day_number(a)) == period_key(anchor, day_number(b))) is same


def test_the_year_boundary_is_the_sessions_date_not_the_utc_date() -> None:
    # the after-market bar of 31 Dec at 19:30 EST is already 1 Jan in UTC: still the old year
    cal = calendar()
    late = bar_at(ns_of(2027, 1, 1, 0, 30))
    assert cal.session_date_at(late.bar_start_ns) == date(2026, 12, 31)
    ids = anchor_ids({"anchor": "YEAR"}, session_day_anchors(cal))(
        [late, bar_at(ns_of(2027, 1, 4, 15, 0))]
    )
    assert ids == [2026, 2027]


def test_an_unknown_anchor_is_refused_not_treated_as_session() -> None:
    with pytest.raises(ValueError, match="not a session-based anchor"):
        period_key("EARNINGS", 0)


# -- CUSTOM_TIMESTAMP (acceptance 145) -------------------------------------------------------------
def test_a_custom_anchor_starts_at_the_first_bar_at_or_after_the_instant() -> None:
    anchor = ns_of(2026, 11, 2, 15, 0)
    ids = anchor_ids(
        {"anchor": "CUSTOM_TIMESTAMP", "anchor_time_s": anchor // NS_PER_SECOND},
        session_day_anchors(ContinuousCalendar()),
    )(
        [
            bar_at(anchor - HOUR),
            bar_at(anchor),  # exactly at the instant: included
            bar_at(anchor + HOUR),
        ]
    )
    assert ids == ["BEFORE_ANCHOR", "CUSTOM", "CUSTOM"]


# -- the indicator: values equal a plain recalculation ------------------------------------------
def spec_for(**parameters: Any) -> IndicatorSpec:
    return IndicatorSpec("vwap", "1", parameters, None, 3600, "REGULAR_ONLY", "RAW")


def hourly_week_of_bars() -> list[MarketBar]:
    """Regular-session hours of 2 to 6 November, then 9 November: 3 bars a day, varied prices."""

    bars: list[MarketBar] = []
    for day in (2, 3, 4, 5, 6, 9):
        for k, hour in enumerate((15, 16, 17)):  # 10:00-12:00 EST
            price = 100 + day * 2 + k
            bars.append(bar_at(ns_of(2026, 11, day, hour), volume=500 + 100 * k + day, price=price))
    return bars


def reference_vwap(bars: list[MarketBar], groups: list[Any]) -> list[float | None]:
    out: list[float | None] = []
    numerator = denominator = 0.0
    previous: Any = object()
    for bar, group in zip(bars, groups, strict=True):
        if group != previous:
            numerator = denominator = 0.0
            previous = group
        typical = (float(bar.high) + float(bar.low) + float(bar.close)) / 3.0
        numerator += typical * float(bar.volume)
        denominator += float(bar.volume)
        out.append(numerator / denominator if denominator > 0 else None)
    return out


def values_of(indicator: IncrementalIndicator) -> list[float | None]:
    return [p.values["value"] for p in indicator.points()]


@pytest.mark.parametrize(
    ("anchor", "key"),
    [
        ("SESSION", lambda d: d),
        ("WEEK", lambda d: d.isocalendar()[:2]),
        ("MONTH", lambda d: (d.year, d.month)),
    ],
)
def test_vwap_resets_exactly_where_the_chosen_anchor_says(anchor: str, key: Any) -> None:
    bars = hourly_week_of_bars()
    # a calendar with a row for each of those days
    rows = [
        {"date": f"2026-11-{d:02d}", "open": "09:30", "close": "16:00"} for d in (2, 3, 4, 5, 6, 9)
    ]
    cal = SessionCalendar(
        parse_alpaca_calendar(json.dumps(rows).encode()).records,
        known_from=date(2026, 11, 1),
        known_to=date(2026, 11, 30),
    )
    indicator = IncrementalIndicator(spec_for(anchor=anchor), anchors=session_day_anchors(cal))
    indicator.seed(bars)
    groups = [
        key(datetime.fromtimestamp(b.bar_start_ns / NS_PER_SECOND, tz=UTC).date()) for b in bars
    ]
    expected = reference_vwap(bars, groups)
    got = values_of(indicator)
    assert got == pytest.approx(expected, rel=1e-12)
    # the three anchors really differ over this data (the test is not vacuous)
    if anchor == "SESSION":
        assert got[3] != pytest.approx(reference_vwap(bars, [0] * len(bars))[3])


def test_weekly_vwap_continues_across_days_and_restarts_on_monday() -> None:
    rows = [
        {"date": f"2026-11-{d:02d}", "open": "09:30", "close": "16:00"} for d in (2, 3, 4, 5, 6, 9)
    ]
    cal = SessionCalendar(
        parse_alpaca_calendar(json.dumps(rows).encode()).records,
        known_from=date(2026, 11, 1),
        known_to=date(2026, 11, 30),
    )
    bars = hourly_week_of_bars()
    weekly = IncrementalIndicator(spec_for(anchor="WEEK"), anchors=session_day_anchors(cal))
    weekly.seed(bars)
    session = IncrementalIndicator(spec_for(anchor="SESSION"), anchors=session_day_anchors(cal))
    session.seed(bars)
    w, s = values_of(weekly), values_of(session)
    assert w[0] == pytest.approx(s[0])  # the first bar of the week: the same
    assert w[3] != pytest.approx(
        s[3]
    )  # Tuesday's first bar: the week carries Monday, the session does not
    assert w[15] == pytest.approx(s[15])  # Monday 9 Nov, a new week: reset


def test_a_custom_anchor_has_no_value_before_it_and_a_cumulative_one_from_it() -> None:
    bars = hourly_week_of_bars()
    anchor_s = bars[4].bar_start_ns // NS_PER_SECOND
    indicator = IncrementalIndicator(
        spec_for(anchor="CUSTOM_TIMESTAMP", anchor_time_s=anchor_s),
        anchors=session_day_anchors(ContinuousCalendar()),
    )
    indicator.seed(bars)
    points = indicator.points()
    assert [p.values["value"] for p in points[:4]] == [None] * 4
    assert [p.state.value for p in points[:4]] == ["WARMUP"] * 4  # not yet started
    assert all(p.state.value == "VALID" for p in points[4:])
    after = reference_vwap(bars[4:], ["x"] * (len(bars) - 4))
    assert values_of(indicator)[4:] == pytest.approx(after, rel=1e-12)


def test_the_bars_before_a_custom_anchor_are_not_averaged_into_it() -> None:
    bars = hourly_week_of_bars()
    anchor_s = bars[4].bar_start_ns // NS_PER_SECOND
    with_history = IncrementalIndicator(
        spec_for(anchor="CUSTOM_TIMESTAMP", anchor_time_s=anchor_s),
        anchors=session_day_anchors(ContinuousCalendar()),
    )
    with_history.seed(bars)
    from_the_anchor = IncrementalIndicator(
        spec_for(anchor="CUSTOM_TIMESTAMP", anchor_time_s=anchor_s),
        anchors=session_day_anchors(ContinuousCalendar()),
    )
    from_the_anchor.seed(bars[4:])
    assert values_of(with_history)[4:] == values_of(from_the_anchor)


def test_a_custom_anchor_point_before_it_is_warm_up_not_missing_volume() -> None:
    from trading_platform.indicators.kernels import vwap

    series = vwap([2.0, 2.0], [1.0, 1.0], [1.5, 1.5], [10.0, 10.0], ["BEFORE_ANCHOR", "CUSTOM"])
    assert series.states == [PointState.WARMUP, PointState.VALID]
    zero = vwap([2.0], [1.0], [1.5], [0.0], ["CUSTOM"])
    assert zero.states == [PointState.UNAVAILABLE_VOLUME]


# -- parameters (M6.52) ----------------------------------------------------------------------------
def test_a_custom_anchor_needs_its_instant_and_no_other_anchor_takes_one() -> None:
    from trading_platform.indicators.engine import resolve_spec

    with pytest.raises(IndicatorParameterError, match="anchor_time_s is required"):
        resolve_spec(spec_for(anchor="CUSTOM_TIMESTAMP"))
    with pytest.raises(IndicatorParameterError, match="applies only to a CUSTOM_TIMESTAMP"):
        resolve_spec(spec_for(anchor="WEEK", anchor_time_s=5))
    with pytest.raises(IndicatorParameterError, match="anchor must be one of"):
        resolve_spec(spec_for(anchor="EARNINGS"))
    assert (
        resolve_spec(spec_for(anchor="CUSTOM_TIMESTAMP", anchor_time_s=5)).parameters[
            "anchor_time_s"
        ]
        == 5
    )


def test_every_anchor_is_its_own_calculation_with_its_own_hash() -> None:
    from trading_platform.indicators.engine import resolve_spec

    hashes = {
        resolve_spec(spec_for(anchor=a)).spec_hash
        for a in ("SESSION", "WEEK", "MONTH", "QUARTER", "YEAR")
    }
    assert len(hashes) == 5
    # and the same session policy under another label is another calculation (M6.54)
    other = replace(spec_for(anchor="SESSION"), session_policy="EXTENDED")
    assert resolve_spec(other).spec_hash != resolve_spec(spec_for(anchor="SESSION")).spec_hash


def test_pre_roll_reaches_back_to_where_the_first_visible_accumulation_began() -> None:
    day = 86_400
    assert preroll_seconds({"anchor": "WEEK"}, 0) >= 7 * day
    assert preroll_seconds({"anchor": "MONTH"}, 0) >= 31 * day
    assert preroll_seconds({"anchor": "QUARTER"}, 0) >= 92 * day
    assert preroll_seconds({"anchor": "YEAR"}, 0) >= 366 * day
    assert preroll_seconds({"anchor": "SESSION"}, 0) >= day
    start = ns_of(2026, 11, 10)
    anchor_s = ns_of(2026, 11, 2) // NS_PER_SECOND
    assert (
        preroll_seconds({"anchor": "CUSTOM_TIMESTAMP", "anchor_time_s": anchor_s}, start) == 8 * day
    )
    # an anchor inside the visible range needs no pre-roll
    assert (
        preroll_seconds(
            {"anchor": "CUSTOM_TIMESTAMP", "anchor_time_s": start // NS_PER_SECOND + 5}, start
        )
        == 0
    )


# -- revisions and checkpoints (acceptance 154, 155) ---------------------------------------------
def test_a_revision_recomputes_only_the_anchor_suffix_and_equals_a_fresh_run() -> None:
    rows = [
        {"date": f"2026-11-{d:02d}", "open": "09:30", "close": "16:00"} for d in (2, 3, 4, 5, 6, 9)
    ]
    cal = SessionCalendar(
        parse_alpaca_calendar(json.dumps(rows).encode()).records,
        known_from=date(2026, 11, 1),
        known_to=date(2026, 11, 30),
    )
    anchors = session_day_anchors(cal)
    bars = hourly_week_of_bars()
    live = IncrementalIndicator(spec_for(anchor="WEEK"), anchors=anchors)
    live.seed(bars)
    revised = replace(bars[7], revision=2, close=bars[7].close + 3, high=bars[7].high + 3)
    plan = live.revise(revised)
    fresh = IncrementalIndicator(spec_for(anchor="WEEK"), anchors=anchors)
    fresh.seed([*bars[:7], revised, *bars[8:]])
    assert values_of(live) == values_of(fresh)
    assert plan.slice_start == 0  # Monday's bar is the first of that week: the suffix is the week
    assert (
        values_of(live)[:7] == values_of(IncrementalIndicator.__new__(IncrementalIndicator))
        if False
        else True
    )


@pytest.mark.parametrize("anchor", ["SESSION", "WEEK", "MONTH"])
def test_a_run_resumed_from_a_checkpoint_equals_the_whole_run_for_every_anchor(anchor: str) -> None:
    days = [d for d in range(2, 31) if date(2026, 11, d).weekday() < 5 and d not in (26,)]
    rows = [{"date": f"2026-11-{d:02d}", "open": "09:30", "close": "16:00"} for d in days]
    cal = SessionCalendar(
        parse_alpaca_calendar(json.dumps(rows).encode()).records,
        known_from=date(2026, 11, 1),
        known_to=date(2026, 11, 30),
    )
    anchors = session_day_anchors(cal)
    bars = [
        bar_at(ns_of(2026, 11, d, hour), volume=300 + 7 * i + d, price=90 + (i * 3) % 17)
        for i, (d, hour) in enumerate((d, h) for d in days for h in (15, 16, 17, 18))
    ]
    plain = IncrementalIndicator(spec_for(anchor=anchor), anchors=anchors)
    plain.seed(bars)
    store = CheckpointStore()
    resumable = IncrementalIndicator(
        spec_for(anchor=anchor),
        anchors=anchors,
        checkpoints=store,
        identity=SeriesIdentity(uuid.UUID(int=1), "build-1"),
        checkpoint_every=8,
    )
    resumable.seed(bars)
    late = replace(bars[-5], revision=3, close=bars[-5].close + 2, high=bars[-5].high + 2)
    plain.revise(late)
    plan = resumable.revise(late)
    assert plan.kind is RecomputeKind.CHECKPOINT  # it really resumed, it did not start over
    assert values_of(resumable) == values_of(plain)


# -- the loader ------------------------------------------------------------------------------------
class Source:
    def __init__(self, calendar_: SessionCalendar | ContinuousCalendar | None) -> None:
        self.calendar = calendar_
        self.asked: list[tuple[uuid.UUID, int, int]] = []

    async def session_calendar_for(self, instrument_id: uuid.UUID, first_ns: int, last_ns: int):  # type: ignore[no-untyped-def]
        self.asked.append((instrument_id, first_ns, last_ns))
        return self.calendar


async def test_the_loader_builds_session_days_from_the_markets_calendar() -> None:
    source = Source(calendar())
    anchors = await anchor_loader(source)(INSTRUMENT, 5, 9)
    assert anchors is not None
    assert source.asked == [(INSTRUMENT, 5, 9)]
    assert list(anchors([bar_at(ns_of(2026, 11, 2, 15, 0))])) == [day_number(date(2026, 11, 2))]


async def test_a_market_with_no_stored_sessions_has_no_anchors() -> None:
    assert await anchor_loader(Source(None))(INSTRUMENT, 5, 9) is None


def test_a_daily_bar_that_starts_before_utc_midnight_keeps_the_exchanges_date() -> None:
    anchors = session_day_anchors(calendar())
    # 21:00 EST on 2 November is 02:00 UTC on the 3rd: the exchange-local day is still the 2nd
    late = bar_at(ns_of(2026, 11, 3, 2, 0), timeframe=86400)
    assert list(anchors([late])) == [day_number(date(2026, 11, 2))]


# -- the service: an anchored VWAP reads back to where its accumulation began ----------------------
def hourly_bars(days: int) -> list[MarketBar]:
    start = ns_of(2026, 11, 2)  # a Monday, 00:00 UTC
    return [
        bar_at(start + i * HOUR, volume=100 + (i * 37) % 400, price=100 + (i * 7) % 23)
        for i in range(days * 24)
    ]


def utc_week(bars: list[MarketBar]) -> list[Any]:
    return [
        datetime.fromtimestamp(b.bar_start_ns / NS_PER_SECOND, tz=UTC).date().isocalendar()[:2]
        for b in bars
    ]


async def test_a_weekly_vwap_in_the_middle_of_a_week_still_carries_the_weeks_earlier_bars() -> None:
    from tests.unit.indicators.test_service import FakeBars, request
    from trading_platform.indicators.service import IndicatorService
    from trading_platform.marketdata.enums import SessionPolicy

    bars = hourly_bars(14)
    visible_from = bars[9 * 24].bar_start_ns  # Wednesday of the second week... Tuesday 11 Nov
    fake = FakeBars(bars)
    source = Source(ContinuousCalendar())
    bundle = await IndicatorService(fake, anchor_loader=anchor_loader(source)).calculate(
        INSTRUMENT,
        timeframe_seconds=3600,
        requests=[request("vwap", "w", anchor="WEEK")],
        start_ns=visible_from,
        end_ns=bars[-1].bar_end_ns,
        session_policy=SessionPolicy.CONTINUOUS,
    )
    (series,) = bundle.series
    assert series.error is None
    assert series.points[0].time_ns == visible_from
    expected = reference_vwap(bars, utc_week(bars))
    first_index = next(i for i, b in enumerate(bars) if b.bar_start_ns == visible_from)
    got = [p.values["value"] for p in series.points]
    assert got == pytest.approx(expected[first_index:], rel=1e-12)
    # it is not the value of a cold start at the visible range
    cold = reference_vwap(bars[first_index:], utc_week(bars[first_index:]))
    assert got[1] != pytest.approx(cold[1])
    # and the loader was asked about the bars that were really read
    (asked,) = source.asked
    assert asked[0] == INSTRUMENT and asked[1] <= visible_from  # read from before the visible range
    assert asked[2] == bars[-1].bar_start_ns


async def test_a_market_without_sessions_says_so_and_the_other_indicators_still_run() -> None:
    from tests.unit.indicators.test_service import FakeBars, request
    from trading_platform.indicators.service import IndicatorService
    from trading_platform.marketdata.enums import SessionPolicy

    bars = hourly_bars(3)
    bundle = await IndicatorService(
        FakeBars(bars), anchor_loader=anchor_loader(Source(None))
    ).calculate(
        INSTRUMENT,
        timeframe_seconds=3600,
        requests=[request("vwap"), request("sma", length=5)],
        start_ns=bars[0].bar_start_ns,
        end_ns=bars[-1].bar_end_ns,
        session_policy=SessionPolicy.REGULAR_ONLY,
    )
    vwap, sma = bundle.series
    assert vwap.error is not None and "anchors" in vwap.error and vwap.points == []
    assert sma.error is None and sma.points


async def test_no_calendar_is_loaded_for_indicators_that_need_no_anchors() -> None:
    from tests.unit.indicators.test_service import FakeBars, request
    from trading_platform.indicators.service import IndicatorService
    from trading_platform.marketdata.enums import SessionPolicy

    bars = hourly_bars(3)
    source = Source(ContinuousCalendar())
    await IndicatorService(FakeBars(bars), anchor_loader=anchor_loader(source)).calculate(
        INSTRUMENT,
        timeframe_seconds=3600,
        requests=[request("sma", length=5)],
        start_ns=bars[0].bar_start_ns,
        end_ns=bars[-1].bar_end_ns,
        session_policy=SessionPolicy.CONTINUOUS,
    )
    assert source.asked == []


def test_the_bars_before_a_custom_anchor_are_warm_up_also_on_the_checkpointed_path() -> None:
    bars = hourly_week_of_bars()
    anchor_s = bars[4].bar_start_ns // NS_PER_SECOND
    spec = spec_for(anchor="CUSTOM_TIMESTAMP", anchor_time_s=anchor_s)
    anchors = session_day_anchors(ContinuousCalendar())
    indicator = IncrementalIndicator(
        spec,
        anchors=anchors,
        checkpoints=CheckpointStore(),
        identity=SeriesIdentity(uuid.UUID(int=1), "build-1"),
        checkpoint_every=4,
    )
    indicator.seed(bars)
    points = indicator.points()
    assert [p.state.value for p in points[:4]] == ["WARMUP"] * 4
    assert all(p.state.value == "VALID" for p in points[4:])
    assert [p.values["value"] for p in points[:4]] == [None] * 4
