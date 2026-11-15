"""VWAP anchors (M6.52-M6.54, M6.221-M6.223): which bars start a new accumulation.

The VWAP algorithm never calculates market sessions from timestamps itself (M6.221). This module
turns what M4 knows about sessions into one anchor id per bar, and the ``anchor`` parameter of the
indicator (SESSION, WEEK, MONTH, QUARTER, YEAR, CUSTOM_TIMESTAMP) chooses how coarse the id is:

* the *session day* of a bar comes from the stored M4 session calendar (U.S. equities: the session
  date of the stored regular / pre-market / after-market row the bar lies in, so an EXTENDED series
  keeps one anchor from pre-market to after-market and a REGULAR_ONLY series cannot see the others),
  or is the UTC day for a continuous market (crypto, configured as UTC in M4.25). The browser's own
  midnight and time zone never take part (M6.53, acceptance 151);
* WEEK, MONTH, QUARTER and YEAR group those session days by the exchange-local calendar date of the
  session (Monday-start ISO weeks), so a week or month boundary falls where the exchange's does;
* CUSTOM_TIMESTAMP anchors at the first bar starting at or after the given instant; bars before it
  belong to no accumulation and have no value (state WARMUP), they are not averaged into the next.

A bar that lies outside every stored session cannot be placed: that is an error naming the problem,
never a guess. Daily and longer bars start at the exchange's midnight, not inside a session row, so
for them the exchange-local date of the bar start is the session day.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Hashable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from trading_platform.indicators.bars import utc_day_anchors
from trading_platform.indicators.recursion import BEFORE_ANCHOR
from trading_platform.indicators.registry import UnsupportedSeriesError
from trading_platform.marketdata.calendar import ContinuousCalendar, SessionCalendar
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar

AnchorOf = Callable[[Sequence[MarketBar]], Sequence[Hashable]]
# instrument, first and last bar start -> the session-day function of that market, or None when its
# sessions are not known (U.S. equities: the stored calendar; crypto: the UTC day)
AnchorLoader = Callable[[uuid.UUID, int, int], Awaitable[AnchorOf | None]]


class CalendarSource(Protocol):
    async def session_calendar_for(
        self, instrument_id: uuid.UUID, first_ns: int, last_ns: int
    ) -> SessionCalendar | ContinuousCalendar | None: ...


EPOCH = date(1970, 1, 1)
SECONDS_PER_DAY = 86_400
DAILY_SECONDS = SECONDS_PER_DAY

# How far back an anchored VWAP must read so the accumulation of the first visible bar starts where
# its anchor starts, in seconds: a session day with a weekend margin, a week, and the calendar
# periods at their longest (M6.72-M6.73: cumulative indicators need the anchor, not a fixed count).
PERIOD_SECONDS: Mapping[str, int] = {
    "SESSION": 4 * SECONDS_PER_DAY,  # a long weekend: the first bar's session began before it
    "WEEK": 8 * SECONDS_PER_DAY,
    "MONTH": 32 * SECONDS_PER_DAY,
    "QUARTER": 93 * SECONDS_PER_DAY,
    "YEAR": 367 * SECONDS_PER_DAY,
}


def day_number(day: date) -> int:
    return (day - EPOCH).days


def _day_of(number: int) -> date:
    return EPOCH + timedelta(days=number)


def period_key(anchor: str, day: int) -> Hashable:
    """The anchor id of a session day for a coarser anchor (calendar of the exchange-local date)."""

    if anchor == "SESSION":
        return day
    local = _day_of(day)
    if anchor == "WEEK":
        iso = local.isocalendar()
        return (iso.year, iso.week)
    if anchor == "MONTH":
        return (local.year, local.month)
    if anchor == "QUARTER":
        return (local.year, (local.month - 1) // 3 + 1)
    if anchor == "YEAR":
        return local.year
    raise ValueError(f"{anchor!r} is not a session-based anchor")


def anchor_ids(parameters: Mapping[str, Any], session_days: AnchorOf) -> AnchorOf:
    """The per-bar anchor function for one VWAP spec, from the function that gives each bar's
    session day. It is a pure function of the bars it is given, as checkpoints require."""

    anchor = str(parameters.get("anchor", "SESSION"))
    if anchor == "CUSTOM_TIMESTAMP":
        anchor_ns = int(parameters.get("anchor_time_s", 0)) * NS_PER_SECOND

        def custom(bars: Sequence[MarketBar]) -> list[Hashable]:
            # one accumulation from the first bar at or after the instant; nothing before it
            return ["CUSTOM" if b.bar_start_ns >= anchor_ns else BEFORE_ANCHOR for b in bars]

        return custom
    if anchor == "SESSION":
        return session_days

    def grouped(bars: Sequence[MarketBar]) -> list[Hashable]:
        return [period_key(anchor, int(day)) for day in session_days(bars)]  # type: ignore[call-overload]

    return grouped


def preroll_seconds(parameters: Mapping[str, Any], first_visible_ns: int) -> int:
    """How many seconds before the visible range an anchored VWAP must start reading."""

    anchor = str(parameters.get("anchor", "SESSION"))
    if anchor == "CUSTOM_TIMESTAMP":
        anchor_ns = int(parameters.get("anchor_time_s", 0)) * NS_PER_SECOND
        return max(0, (first_visible_ns - anchor_ns) // NS_PER_SECOND)
    return PERIOD_SECONDS.get(anchor, 0)


def anchor_loader(source: CalendarSource, *, zone: str = "America/New_York") -> AnchorLoader:
    async def load(instrument_id: uuid.UUID, first_ns: int, last_ns: int) -> AnchorOf | None:
        calendar = await source.session_calendar_for(instrument_id, first_ns, last_ns)
        return None if calendar is None else session_day_anchors(calendar, zone=zone)

    return load


def session_day_anchors(
    calendar: SessionCalendar | ContinuousCalendar, *, zone: str = "America/New_York"
) -> AnchorOf:
    """Each bar's session day from the stored calendar (or the UTC day for a continuous market)."""

    if isinstance(calendar, ContinuousCalendar):
        return utc_day_anchors
    local_zone = ZoneInfo(zone)

    def anchors(bars: Sequence[MarketBar]) -> list[int]:
        days: list[int] = []
        for bar in bars:
            session = calendar.session_date_at(bar.bar_start_ns)
            if session is None and bar.timeframe_seconds >= DAILY_SECONDS:
                # a daily bar starts at the exchange's midnight, which is between sessions
                moment = datetime.fromtimestamp(bar.bar_start_ns / NS_PER_SECOND, tz=UTC)
                session = moment.astimezone(local_zone).date()
            if session is None:
                raise UnsupportedSeriesError(
                    "a bar lies outside every stored market session, so its VWAP anchor is "
                    "unknown (the session calendar of this market has no row for it)"
                )
            days.append(day_number(session))
        return days

    return anchors
