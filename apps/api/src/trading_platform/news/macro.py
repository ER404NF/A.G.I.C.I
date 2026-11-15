"""Macro release values and surprises (M9.23): what an official release said, what was expected, and
how far apart they were, only when that can be said honestly.

An official release can state an ACTUAL for its period, what it PREVIOUSLY said for the period
before and what it now says for that period (REVISED_PREVIOUS), each with its period, unit and
seasonal adjustment. A CONSENSUS is a different thing from a different source: a forecast taken
before the release, written by a person with the provider named, and never by a model (M9.23: "AI
must never invent consensus"). The two are stored apart and meet only here.

    surprise = actual - consensus                                 (if the consensus is valid)
    z        = surprise / sigma of the earlier surprises            (with enough history)

A consensus is valid for a release only if it is for the same series and period, in the same unit
and seasonal adjustment (unknown is not the same as anything), was taken at or before the release,
and had been RECORDED here at or before the release: a forecast written down after the number is out
is not a forecast. Otherwise there is no surprise and the reason is said, in a closed list, never as
a zero. Everything is append-only and point in time: a revised value is a new row, and a view as of
T sees the latest row recorded by T, so a revision made later never rewrites what was known earlier.
"""

from __future__ import annotations

import calendar
import re
import statistics
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.news.models import MacroReleaseValue, NewsItem, ScheduledEvent
from trading_platform.news.taxonomy import (
    MACRO_KINDS,
    MACRO_UNITS,
    QUERY_ORIGINS,
    SEASONAL_ADJUSTMENTS,
)

KEY = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}")
PLACES = 10  # decimal places the column keeps; more would be rounded silently
MIN_HISTORY = 8  # earlier surprises needed before a standardized one is said
MAX_NOTE = 500
MAX_ABS = Decimal("1e19")


class MacroError(ValueError):
    """A value is refused (not a number, from the future, a model's consensus, no source) or cannot
    be found."""


class MacroReason(StrEnum):
    """Why there is no surprise, or no standardized one: a closed list, never a zero."""

    NO_ACTUAL = "NO_ACTUAL"
    NO_CONSENSUS = "NO_CONSENSUS"
    UNIT_MISMATCH = "UNIT_MISMATCH"
    ADJUSTMENT_MISMATCH = "ADJUSTMENT_MISMATCH"
    ADJUSTMENT_UNKNOWN = "ADJUSTMENT_UNKNOWN"
    CONSENSUS_AFTER_RELEASE = "CONSENSUS_AFTER_RELEASE"
    NO_SURPRISE = "NO_SURPRISE"
    TOO_LITTLE_HISTORY = "TOO_LITTLE_HISTORY"
    ZERO_DISPERSION = "ZERO_DISPERSION"


# -- periods ------------------------------------------------------------------------------------
_PERIOD = re.compile(
    r"^(?P<y>\d{4})(?:-(?:(?P<m>0[1-9]|1[0-2])(?:-(?P<d>0[1-9]|[12]\d|3[01]))?|Q(?P<q>[1-4])))?$"
)


def parse_period(label: str) -> tuple[str, date, date]:
    """``2026``, ``2026-09``, ``2026-Q3`` or ``2026-09-15`` as its label and first and last day."""

    match = _PERIOD.match(label.strip())
    if match is None:
        raise MacroError(f"{label!r} is not a period: use 2026, 2026-09, 2026-Q3 or 2026-09-15")
    year = int(match["y"])
    if match["q"]:
        first_month = 3 * (int(match["q"]) - 1) + 1
        return (
            f"{year}-Q{match['q']}",
            date(year, first_month, 1),
            date(year, first_month + 2, calendar.monthrange(year, first_month + 2)[1]),
        )
    if match["d"]:
        try:
            day = date(year, int(match["m"]), int(match["d"]))
        except ValueError as exc:
            raise MacroError(f"{label!r} is not a day on the calendar") from exc
        return day.isoformat(), day, day
    if match["m"]:
        month = int(match["m"])
        return (
            f"{year}-{month:02d}",
            date(year, month, 1),
            date(year, month, calendar.monthrange(year, month)[1]),
        )
    return str(year), date(year, 1, 1), date(year, 12, 31)


# -- the pure half: values, surprises -----------------------------------------------------------
@dataclass(frozen=True)
class Point:
    """What the arithmetic needs of a stored value."""

    value_id: uuid.UUID
    series_key: str
    release_period: str
    period: str
    kind: str
    value: Decimal
    unit: str
    seasonal_adjustment: str
    release_time: datetime
    observed_at: datetime
    source_name: str
    source_url: str | None
    news_id: uuid.UUID | None
    origin: str


def to_point(row: MacroReleaseValue) -> Point:
    return Point(
        row.value_id,
        row.series_key,
        row.release_period,
        row.period,
        row.kind,
        row.value,
        row.unit,
        row.seasonal_adjustment,
        row.release_time,
        row.observed_at,
        row.source_name,
        row.source_url,
        row.news_id,
        row.origin,
    )


def latest(points: Sequence[Point], as_of: datetime | None) -> Point | None:
    """The row recorded last by ``as_of`` (the newest, with no time given)."""

    held = [p for p in points if as_of is None or p.observed_at <= as_of]
    return max(held, key=lambda p: (p.observed_at, str(p.value_id)), default=None)


@dataclass(frozen=True)
class Surprise:
    value: Decimal | None
    reason: MacroReason | None


def surprise(actual: Point | None, consensus: Point | None) -> Surprise:
    """``actual - consensus``, or why not. Both must already be the rows to compare (the latest
    recorded by the moment asked about); this decides whether they CAN be compared."""

    if actual is None:
        return Surprise(None, MacroReason.NO_ACTUAL)
    if consensus is None:
        return Surprise(None, MacroReason.NO_CONSENSUS)
    if actual.unit != consensus.unit:
        return Surprise(None, MacroReason.UNIT_MISMATCH)
    if "UNKNOWN" in (actual.seasonal_adjustment, consensus.seasonal_adjustment):
        return Surprise(None, MacroReason.ADJUSTMENT_UNKNOWN)
    if actual.seasonal_adjustment != consensus.seasonal_adjustment:
        return Surprise(None, MacroReason.ADJUSTMENT_MISMATCH)
    # a forecast was made before the number, and written down here before it too
    if consensus.release_time > actual.release_time or consensus.observed_at > actual.release_time:
        return Surprise(None, MacroReason.CONSENSUS_AFTER_RELEASE)
    return Surprise(actual.value - consensus.value, None)


@dataclass(frozen=True)
class Standardized:
    value: Decimal | None
    reason: MacroReason | None
    history: int  # earlier surprises it was measured against


def standardized(this: Surprise, history: Sequence[Decimal]) -> Standardized:
    """The surprise in units of how surprising this series usually is: against the sample standard
    deviation of its EARLIER surprises (at least ``MIN_HISTORY``), never including itself."""

    if this.value is None:
        return Standardized(None, MacroReason.NO_SURPRISE, len(history))
    if len(history) < MIN_HISTORY:
        return Standardized(None, MacroReason.TOO_LITTLE_HISTORY, len(history))
    deviation = Decimal(str(statistics.stdev(float(h) for h in history)))
    if deviation == 0:
        return Standardized(None, MacroReason.ZERO_DISPERSION, len(history))
    return Standardized((this.value / deviation).quantize(Decimal("0.0001")), None, len(history))


@dataclass(frozen=True)
class Release:
    """One release of a series, as known at a moment."""

    series_key: str
    release_period: str
    release_time: datetime
    actual: Point  # a release is one that has an actual: without one it is not listed
    previous: Point | None
    revised_previous: Point | None
    consensus: Point | None
    surprise: Surprise
    standardized: Standardized


def assemble(points: Sequence[Point], as_of: datetime | None) -> list[Release]:
    """Every release of one series in ``points``, newest first, as known at ``as_of``."""

    by_period: dict[str, list[Point]] = defaultdict(list)
    for point in points:
        by_period[point.release_period].append(point)

    def pick(rows: list[Point], kind: str) -> Point | None:
        return latest([p for p in rows if p.kind == kind], as_of)

    built: list[tuple[Release, Decimal | None]] = []
    for release_period, rows in by_period.items():
        actual = pick(rows, "ACTUAL")
        if actual is None:
            continue  # a consensus or a previous with no actual is not a release yet
        candidates = [p for p in rows if p.kind == "CONSENSUS"]
        # the consensus that was on record when the number came out, else say what was recorded
        # later
        before = latest([p for p in candidates if p.observed_at <= actual.release_time], as_of)
        consensus = before or latest(candidates, as_of)
        result = surprise(actual, consensus)
        built.append(
            (
                Release(
                    actual.series_key,
                    release_period,
                    actual.release_time,
                    actual,
                    pick(rows, "PREVIOUS"),
                    pick(rows, "REVISED_PREVIOUS"),
                    consensus,
                    result,
                    Standardized(None, MacroReason.NO_SURPRISE, 0),
                ),
                result.value,
            )
        )
    built.sort(key=lambda pair: pair[0].release_time)
    releases: list[Release] = []
    for index, (release, _value) in enumerate(built):
        comparable = [
            earlier_value
            for earlier, earlier_value in built[:index]
            if earlier_value is not None
            and earlier.actual.unit == release.actual.unit
            and earlier.actual.seasonal_adjustment == release.actual.seasonal_adjustment
        ]
        releases.append(
            Release(
                release.series_key,
                release.release_period,
                release.release_time,
                release.actual,
                release.previous,
                release.revised_previous,
                release.consensus,
                release.surprise,
                standardized(release.surprise, comparable),
            )
        )
    return list(reversed(releases))


# -- the database half --------------------------------------------------------------------------
def _aware(**moments: datetime | None) -> None:
    for name, moment in moments.items():
        if moment is not None and moment.tzinfo is None:
            raise MacroError(f"{name} must include a time zone")


def _text(value: str | None, what: str, limit: int) -> str | None:
    cleaned = " ".join((value or "").split())
    if len(cleaned) > limit:
        raise MacroError(f"{what} is at most {limit} characters")
    return cleaned or None


def _required(value: str | None, what: str, limit: int) -> str:
    cleaned = _text(value, what, limit)
    if cleaned is None:
        raise MacroError(f"say {what}")
    return cleaned


async def add_value(
    session: AsyncSession,
    *,
    series_key: str,
    kind: str,
    period: str,
    value: Decimal | str,
    unit: str,
    seasonal_adjustment: str,
    release_time: datetime,
    source_name: str,
    basis: str,
    release_period: str | None = None,
    source_url: str | None = None,
    news_id: uuid.UUID | None = None,
    calendar_key: str | None = None,
    origin: str = "PERSON",
    note: str | None = None,
    now: datetime,
) -> MacroReleaseValue:
    """Record one number. Recorded NOW (never backdated); audited in the same transaction."""

    _aware(now=now, release_time=release_time)
    if KEY.fullmatch(series_key) is None:
        raise MacroError(
            "the series key is lower-case letters, digits, '.', '_' and '-', 1 to 100 characters"
        )
    if kind not in MACRO_KINDS:
        raise MacroError(f"the kind is one of {', '.join(MACRO_KINDS)}")
    if unit not in MACRO_UNITS:
        raise MacroError(f"the unit is one of {', '.join(MACRO_UNITS)}")
    if seasonal_adjustment not in SEASONAL_ADJUSTMENTS:
        raise MacroError(f"the seasonal adjustment is one of {', '.join(SEASONAL_ADJUSTMENTS)}")
    if origin not in QUERY_ORIGINS:
        raise MacroError(f"the origin is one of {', '.join(QUERY_ORIGINS)}")
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise MacroError(f"{value!r} is not a number") from exc
    if not number.is_finite() or abs(number) >= MAX_ABS:
        raise MacroError("a value is a finite number of reasonable size")
    exponent = number.normalize().as_tuple().exponent
    if isinstance(exponent, int) and -exponent > PLACES:
        raise MacroError(f"a value has at most {PLACES} decimal places (more would be rounded)")
    label, start, end = parse_period(period)
    if kind in ("ACTUAL", "CONSENSUS"):
        if release_period is not None and parse_period(release_period)[0] != label:
            raise MacroError("an actual or a consensus is for the period of its own release")
        release_label = label
    else:
        if release_period is None:
            raise MacroError(
                f"a {kind} is about the period before a release: name the release's period"
            )
        release_label, release_start, _release_end = parse_period(release_period)
        if start >= release_start:
            raise MacroError("the previous period must come before the release's period")
    if release_time > now:
        raise MacroError(
            "that has not happened yet: "
            + (
                "a forecast cannot be taken in the future"
                if kind == "CONSENSUS"
                else "a release cannot be recorded before it is published"
            )
        )
    if kind == "CONSENSUS":
        if origin != "PERSON":
            raise MacroError("a consensus is written by a person: a model never invents one")
        source_kind = "CONSENSUS_PROVIDER"
    else:
        source_kind = "OFFICIAL_RELEASE"
    name = _required(
        source_name, "the source: who published it (or, for a consensus, the provider)", 200
    )
    reason = _required(basis, "where it was read: a basis", 500)
    why = _text(note, "the note", MAX_NOTE)
    url = (source_url or "").strip() or None
    if url is not None and not url.startswith("https://"):
        raise MacroError("a source link is an https address")
    if kind != "CONSENSUS" and url is None and news_id is None:
        raise MacroError("an official value says where it is published: a link or the news item")
    if news_id is not None and await session.get(NewsItem, news_id) is None:
        raise MacroError(f"no news item {news_id}")
    event_id = None
    if calendar_key is not None:
        event = (
            await session.execute(
                select(ScheduledEvent).where(ScheduledEvent.calendar_key == calendar_key)
            )
        ).scalar_one_or_none()
        if event is None:
            raise MacroError(f"no calendar entry {calendar_key!r}")
        event_id = event.scheduled_event_id
    existing = (
        await session.execute(
            select(MacroReleaseValue)
            .where(
                MacroReleaseValue.series_key == series_key,
                MacroReleaseValue.kind == kind,
                MacroReleaseValue.period == label,
                MacroReleaseValue.release_period == release_label,
                MacroReleaseValue.source_name == name,
            )
            .order_by(MacroReleaseValue.observed_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if (
        existing is not None
        and existing.value == number
        and existing.unit == unit
        and existing.seasonal_adjustment == seasonal_adjustment
        and existing.release_time == release_time
    ):
        raise MacroError("that value is already recorded: record it again only if it changed")
    row = MacroReleaseValue(
        value_id=uuid.uuid4(),
        series_key=series_key,
        release_period=release_label,
        period=label,
        period_start=start,
        period_end=end,
        kind=kind,
        value=number,
        unit=unit,
        seasonal_adjustment=seasonal_adjustment,
        release_time=release_time,
        observed_at=now,
        scheduled_event_id=event_id,
        news_id=news_id,
        source_kind=source_kind,
        source_name=name,
        source_url=url,
        basis=reason,
        origin=origin,
        note=why,
        created_at=now,
    )
    session.add(row)
    AuditRepository(session).add(
        build_audit_event(
            AuditEventName.NEWS_MACRO_VALUE_RECORDED,
            occurred_at=now,
            outcome="success",
            severity="info",
            actor_type="cli",
            resource_type="macro_release_value",
            resource_id=str(row.value_id),
            metadata={
                "series_key": series_key,
                "kind": kind,
                "period": label,
                "value": format(number, "f"),
                "unit": unit,
                "source": name,
                "revision": existing is not None,
                "origin": origin,
            },
        )
    )
    await session.flush()
    return row


async def series_points(session: AsyncSession, series_key: str) -> list[Point]:
    rows = (
        await session.execute(
            select(MacroReleaseValue)
            .where(MacroReleaseValue.series_key == series_key)
            .order_by(MacroReleaseValue.observed_at, MacroReleaseValue.value_id)
        )
    ).scalars()
    return [to_point(row) for row in rows]


async def releases(
    session: AsyncSession, series_key: str, as_of: datetime | None = None
) -> list[Release]:
    """The releases of a series, newest first, as known at ``as_of``."""

    _aware(as_of=as_of)
    return assemble(await series_points(session, series_key), as_of)


async def series_keys(session: AsyncSession) -> list[str]:
    return list(
        (
            await session.execute(
                select(MacroReleaseValue.series_key)
                .distinct()
                .order_by(MacroReleaseValue.series_key)
            )
        ).scalars()
    )


__all__ = [
    "MIN_HISTORY",
    "MacroError",
    "Point",
    "Release",
    "Standardized",
    "Surprise",
    "MacroReason",
    "add_value",
    "assemble",
    "latest",
    "parse_period",
    "releases",
    "series_keys",
    "series_points",
    "standardized",
    "surprise",
    "to_point",
]
