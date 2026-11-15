"""Session calendars (M4.25, M4.42-M4.44, M4.105-M4.106).

A calendar is DATA from a source, never arithmetic: exchange holidays and early closes are not
derivable from weekdays, so ``SessionCalendar`` is built from stored session rows (Alpaca's
calendar for U.S. equities; configuration/source metadata for BIST, whose sessions and auctions
are deliberately not hard-coded here). Crypto is the one exception because it has no closures:
``ContinuousCalendar`` is 24/7 UTC (M4.25).

All instants are UTC. Local wall-clock times from a source are converted with the IANA zone
(``zoneinfo``), which is what makes the U.S. spring/fall DST transitions come out right: 09:30
New York is 13:30 UTC in summer and 14:30 UTC in winter.

Outside the dates a calendar knows about, the market state is UNKNOWN, not CLOSED: "no row"
must never be read as "the market is closed".
"""

from __future__ import annotations

import json
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from trading_platform.instruments.parsers.common import (
    ParseResult,
    ParseWarning,
    SchemaMismatchError,
    decode_text,
)
from trading_platform.marketdata.enums import SessionKind
from trading_platform.marketdata.freshness import MarketState
from trading_platform.marketdata.models import NS_PER_SECOND

US_EQUITY_GROUP = "US_EQUITY"
NEW_YORK = "America/New_York"


@dataclass(frozen=True)
class SessionRow:
    venue_group: str
    session_date: date
    session_kind: SessionKind
    open_at: datetime  # UTC
    close_at: datetime  # UTC (exclusive)

    def __post_init__(self) -> None:
        if self.open_at.tzinfo is None or self.close_at.tzinfo is None:
            raise ValueError("session instants must be timezone-aware")
        if not self.open_at < self.close_at:
            raise ValueError("a session must open before it closes")

    @property
    def open_ns(self) -> int:
        return _to_ns(self.open_at)

    @property
    def close_ns(self) -> int:
        return _to_ns(self.close_at)


def _to_ns(moment: datetime) -> int:
    utc = moment.astimezone(UTC)
    return int(utc.timestamp()) * NS_PER_SECOND + utc.microsecond * 1000


def local_to_utc(day: date, wall: time, zone: str) -> datetime:
    """A local wall-clock time on ``day`` as a UTC instant (DST aware)."""

    return datetime.combine(day, wall, tzinfo=ZoneInfo(zone)).astimezone(UTC)


def render_local(ns: int, zone: str) -> str:
    """Display an instant in a zone (e.g. an ECB CET/CEST time); the stored value is untouched."""

    moment = datetime.fromtimestamp(ns / NS_PER_SECOND, tz=UTC).astimezone(ZoneInfo(zone))
    return moment.isoformat()


# -- parsing ----------------------------------------------------------------------------------
def _hhmm(value: str) -> time:
    cleaned = value.strip().replace(":", "")
    if len(cleaned) != 4 or not cleaned.isdigit():
        raise ValueError(f"not an HHMM time: {value!r}")
    return time(int(cleaned[:2]), int(cleaned[2:]))


def parse_alpaca_calendar(
    data: bytes, *, zone: str = NEW_YORK, venue_group: str = US_EQUITY_GROUP
) -> ParseResult[SessionRow]:
    """``[{"date": "2026-09-21", "open": "09:30", "close": "16:00", "session_open": "0400",
    "session_close": "2000"}, ...]`` -> REGULAR (+ PREMARKET / AFTERMARKET when the extended
    times are given). An early close is simply an earlier ``close``; nothing is assumed."""

    text = decode_text(data)
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SchemaMismatchError(f"not valid JSON: {exc.msg}") from exc
    if not isinstance(document, list):
        raise SchemaMismatchError("calendar response is not a list of days")

    result: ParseResult[SessionRow] = ParseResult()
    for index, entry in enumerate(document):
        result.total_rows += 1
        try:
            if not isinstance(entry, dict):
                raise ValueError("entry is not an object")
            day = date.fromisoformat(str(entry["date"]))
            regular_open, regular_close = _hhmm(str(entry["open"])), _hhmm(str(entry["close"]))
            rows = [
                SessionRow(
                    venue_group,
                    day,
                    SessionKind.REGULAR,
                    local_to_utc(day, regular_open, zone),
                    local_to_utc(day, regular_close, zone),
                )
            ]
            extended_open, extended_close = entry.get("session_open"), entry.get("session_close")
            if extended_open and _hhmm(str(extended_open)) < regular_open:
                rows.append(
                    SessionRow(
                        venue_group,
                        day,
                        SessionKind.PREMARKET,
                        local_to_utc(day, _hhmm(str(extended_open)), zone),
                        local_to_utc(day, regular_open, zone),
                    )
                )
            if extended_close and _hhmm(str(extended_close)) > regular_close:
                rows.append(
                    SessionRow(
                        venue_group,
                        day,
                        SessionKind.AFTERMARKET,
                        local_to_utc(day, regular_close, zone),
                        local_to_utc(day, _hhmm(str(extended_close)), zone),
                    )
                )
            result.records.extend(rows)
        except (KeyError, ValueError) as exc:
            result.unparsable += 1
            result.warnings.append(ParseWarning("INVALID_ROW", f"day {index}: {exc}", None))
    return result


# -- calendars --------------------------------------------------------------------------------
class SessionCalendar:
    """Built from session rows; answers state/kind/expected-bucket questions in UTC."""

    def __init__(self, rows: Sequence[SessionRow], *, known_from: date, known_to: date) -> None:
        if known_to < known_from:
            raise ValueError("known_to must not precede known_from")
        self._rows = sorted(rows, key=lambda r: (r.open_ns, r.close_ns))
        self._opens = [r.open_ns for r in self._rows]
        self._known_from, self._known_to = known_from, known_to

    @property
    def has_rows(self) -> bool:
        return bool(self._rows)

    def _covering(self, ns: int) -> SessionRow | None:
        position = bisect_right(self._opens, ns) - 1
        for candidate in range(position, max(position - 3, -1), -1):  # rows may abut/overlap
            row = self._rows[candidate]
            if row.open_ns <= ns < row.close_ns:
                return row
        return None

    def _is_known(self, ns: int) -> bool:
        moment = datetime.fromtimestamp(ns / NS_PER_SECOND, tz=UTC).date()
        return self._known_from <= moment <= self._known_to

    def kind_at(self, ns: int) -> SessionKind:
        row = self._covering(ns)
        return row.session_kind if row else SessionKind.UNKNOWN

    def session_date_at(self, ns: int) -> date | None:
        """The trading day of the stored session (regular, pre-market or after-market) the instant
        lies in, or None when it lies in none: a gap between sessions is not a day of its own."""

        row = self._covering(ns)
        return row.session_date if row else None

    def state_at(self, ns: int) -> MarketState:
        row = self._covering(ns)
        if row is not None:
            return {
                SessionKind.REGULAR: MarketState.OPEN,
                SessionKind.PREMARKET: MarketState.PREMARKET,
                SessionKind.AFTERMARKET: MarketState.AFTERMARKET,
            }.get(row.session_kind, MarketState.UNKNOWN)
        return MarketState.CLOSED if self._is_known(ns) else MarketState.UNKNOWN

    def last_close_ns(self, now_ns: int, kind: SessionKind = SessionKind.REGULAR) -> int | None:
        closes = [r.close_ns for r in self._rows if r.session_kind is kind and r.close_ns <= now_ns]
        return max(closes) if closes else None

    def expected_starts(
        self,
        start_ns: int,
        end_ns: int,
        timeframe_seconds: int,
        kinds: frozenset[SessionKind] = frozenset({SessionKind.REGULAR}),
    ) -> list[int]:
        """Bucket starts in ``[start_ns, end_ns)`` whose WHOLE bar lies inside a session of one
        of ``kinds``. Weekends, holidays and the hours between sessions are simply absent, so
        they can never be reported as gaps."""

        span = timeframe_seconds * NS_PER_SECOND
        starts: list[int] = []
        for row in self._rows:
            if row.session_kind not in kinds or row.close_ns <= start_ns or row.open_ns >= end_ns:
                continue
            first = max(row.open_ns, start_ns)
            cursor = first + (-first) % span  # align up to the timeframe grid
            while cursor + span <= row.close_ns and cursor < end_ns:
                starts.append(cursor)
                cursor += span
        return sorted(set(starts))

    def session_classifier(self) -> Callable[[int], SessionKind]:
        return self.kind_at


class ContinuousCalendar:
    """Crypto: no closures, UTC, daily boundary 00:00 UTC (M4.25)."""

    def kind_at(self, ns: int) -> SessionKind:
        return SessionKind.CONTINUOUS_24_7

    def state_at(self, ns: int) -> MarketState:
        return MarketState.CONTINUOUS

    def last_close_ns(self, now_ns: int, kind: SessionKind = SessionKind.REGULAR) -> int | None:
        return None  # never closes

    def expected_starts(
        self,
        start_ns: int,
        end_ns: int,
        timeframe_seconds: int,
        kinds: frozenset[SessionKind] = frozenset(),
    ) -> list[int]:
        span = timeframe_seconds * NS_PER_SECOND
        first = start_ns + (-start_ns) % span
        return list(range(first, end_ns - span + 1, span)) if end_ns - first >= span else []

    def session_classifier(self) -> Callable[[int], SessionKind]:
        return self.kind_at


def utc_day_start_ns(moment: datetime) -> int:
    """The 00:00 UTC boundary of ``moment``'s day (the crypto daily boundary)."""

    day = moment.astimezone(UTC).date()
    return _to_ns(datetime.combine(day, time(0, 0), tzinfo=UTC))
