"""The calendar of scheduled events (M9.22): what is going to happen, as the calendar said it then.

FOMC meetings, CPI and employment releases, known earnings dates and KAP's expected reporting
windows are things that have not happened yet and whose date can still move. M9.22 asks for a
point-in-time calendar: "Schedule revisions must be historical. Backtests cannot use today's
corrected calendar as if it was known earlier."

So an entry (``ScheduledEvent``) is only a stable identity, and every statement about WHEN it
is, and whether that is firm, is a revision that is appended and never edited. A revision is
stamped with the moment this system recorded it, which is always "now": a schedule cannot be
recorded as if it had been known earlier, so a view as of T shows the latest revision recorded by
T and nothing later.

A person records the calendar (with where it comes from) and every recording is audited. Nothing is
fetched: the spec names no calendar source or adapter, and one is not invented.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import and_, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.instruments.models import Issuer
from trading_platform.news.models import ScheduledEvent, ScheduledEventRevision
from trading_platform.news.taxonomy import (
    EVENT_TYPES,
    SCHEDULE_STATUSES,
    SchedulePrecision,
    ScheduleStatus,
)

KEY = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$")
MAX_TITLE = 200
MAX_BASIS = 1000
MAX_NOTE = 1000
MAX_URL = 2000


class ScheduleError(ValueError):
    """The recording was refused; nothing was written."""


def _aware(**moments: datetime | None) -> None:
    for name, moment in moments.items():
        if moment is not None and moment.tzinfo is None:
            raise ScheduleError(f"`{name}` must include a time zone")


def _text(value: str | None, what: str, limit: int, *, required: bool) -> str | None:
    text = (value or "").strip()
    if not text:
        if required:
            raise ScheduleError(f"say {what}")
        return None
    if len(text) > limit:
        raise ScheduleError(f"{what} is {len(text)} characters; the limit is {limit}")
    return text


def _url(value: str | None) -> str | None:
    link = _text(value, "the source address", MAX_URL, required=False)
    if link is not None and not link.startswith("https://"):
        raise ScheduleError("the source address must be an https:// address")
    return link


def _precision(start: datetime, end: datetime | None) -> str:
    if end is None:
        return SchedulePrecision.EXACT.value
    if end <= start:
        raise ScheduleError("a window must end after it starts")
    return SchedulePrecision.WINDOW.value


def _audit(
    session: AsyncSession, event: ScheduledEvent, revision: ScheduledEventRevision, now: datetime
) -> None:
    AuditRepository(session).add(
        build_audit_event(
            AuditEventName.NEWS_SCHEDULE_RECORDED,
            occurred_at=now,
            outcome="success",
            severity="info",
            actor_type="cli",
            resource_type="scheduled_event",
            resource_id=str(event.scheduled_event_id),
            metadata={
                "calendar_key": event.calendar_key,
                "revision_number": revision.revision_number,
                "status": revision.status,
                "window_start": revision.window_start.isoformat(),
                "window_end": revision.window_end.isoformat() if revision.window_end else None,
                "basis": revision.basis,
                "note": revision.note,
            },
        )
    )


async def create_scheduled_event(
    session: AsyncSession,
    *,
    calendar_key: str,
    title: str,
    expected_event_type: str | None = None,
    issuer_id: uuid.UUID | None = None,
    start: datetime,
    end: datetime | None = None,
    status: str,
    basis: str,
    source_url: str | None = None,
    source_published_at: datetime | None = None,
    now: datetime,
) -> ScheduledEventRevision:
    """Add an entry to the calendar with its first revision, recorded now."""

    _aware(now=now, start=start, end=end, source_published_at=source_published_at)
    if KEY.fullmatch(calendar_key) is None:
        raise ScheduleError(
            "the key is 1 to 100 characters: lower-case letters, digits, '.', '_' and '-', "
            "starting with a letter or digit"
        )
    name = _text(title, "what it is: a title", MAX_TITLE, required=True)
    if status not in SCHEDULE_STATUSES:
        raise ScheduleError(f"status must be one of {', '.join(SCHEDULE_STATUSES)}")
    if status == ScheduleStatus.CANCELLED.value:
        raise ScheduleError("a new entry cannot start out cancelled")
    if expected_event_type is not None and expected_event_type not in EVENT_TYPES:
        raise ScheduleError(f"{expected_event_type!r} is not an event type of the taxonomy")
    if issuer_id is not None and await session.get(Issuer, issuer_id) is None:
        raise ScheduleError(f"no issuer {issuer_id}")
    precision = _precision(start, end)
    reason = _text(basis, "where the schedule comes from: a basis", MAX_BASIS, required=True)
    taken = await session.scalar(
        select(ScheduledEvent.scheduled_event_id).where(ScheduledEvent.calendar_key == calendar_key)
    )
    if taken is not None:
        raise ScheduleError(f"{calendar_key!r} is already on the calendar; revise it instead")
    event = ScheduledEvent(
        scheduled_event_id=uuid.uuid4(),
        calendar_key=calendar_key,
        title=name or "",
        expected_event_type=expected_event_type,
        issuer_id=issuer_id,
        created_at=now,
    )
    session.add(event)
    await session.flush()
    revision = ScheduledEventRevision(
        revision_id=uuid.uuid4(),
        scheduled_event_id=event.scheduled_event_id,
        revision_number=1,
        observed_at=now,
        window_start=start,
        window_end=end,
        time_precision=precision,
        status=status,
        basis=reason or "",
        source_url=_url(source_url),
        source_published_at=source_published_at,
        note=None,
        created_at=now,
    )
    session.add(revision)
    _audit(session, event, revision, now)
    await session.flush()
    return revision


async def current_revision(
    session: AsyncSession, calendar_key: str
) -> tuple[ScheduledEvent, ScheduledEventRevision]:
    """The entry and its latest revision (what a person is about to change)."""

    event = (
        await session.execute(
            select(ScheduledEvent).where(ScheduledEvent.calendar_key == calendar_key)
        )
    ).scalar_one_or_none()
    if event is None:
        raise ScheduleError(f"{calendar_key!r} is not on the calendar")
    revision = (
        await session.execute(
            select(ScheduledEventRevision)
            .where(ScheduledEventRevision.scheduled_event_id == event.scheduled_event_id)
            .order_by(ScheduledEventRevision.revision_number.desc())
            .limit(1)
        )
    ).scalar_one()
    return event, revision


async def revise_scheduled_event(
    session: AsyncSession,
    calendar_key: str,
    *,
    start: datetime,
    end: datetime | None,
    status: str,
    basis: str,
    source_url: str | None = None,
    source_published_at: datetime | None = None,
    note: str | None = None,
    now: datetime,
) -> ScheduledEventRevision:
    """Record that the calendar now says something different. The earlier revisions stay, and a
    view from before this moment still shows them."""

    _aware(now=now, start=start, end=end, source_published_at=source_published_at)
    if status not in SCHEDULE_STATUSES:
        raise ScheduleError(f"status must be one of {', '.join(SCHEDULE_STATUSES)}")
    precision = _precision(start, end)
    reason = _text(basis, "where the change comes from: a basis", MAX_BASIS, required=True)
    why = _text(note, "the note", MAX_NOTE, required=False)
    event = (
        await session.execute(
            select(ScheduledEvent)
            .where(ScheduledEvent.calendar_key == calendar_key)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if event is None:
        raise ScheduleError(f"{calendar_key!r} is not on the calendar")
    latest = (
        await session.execute(
            select(ScheduledEventRevision)
            .where(ScheduledEventRevision.scheduled_event_id == event.scheduled_event_id)
            .order_by(ScheduledEventRevision.revision_number.desc())
            .limit(1)
        )
    ).scalar_one()
    if now < latest.observed_at:
        raise ScheduleError(
            f"revision {latest.revision_number} was recorded at {latest.observed_at.isoformat()}; "
            "a later one cannot be recorded as earlier"
        )
    if (start, end, status) == (latest.window_start, latest.window_end, latest.status):
        raise ScheduleError("nothing changed: the time and the status are what the calendar says")
    revision = ScheduledEventRevision(
        revision_id=uuid.uuid4(),
        scheduled_event_id=event.scheduled_event_id,
        revision_number=latest.revision_number + 1,
        observed_at=now,
        window_start=start,
        window_end=end,
        time_precision=precision,
        status=status,
        basis=reason or "",
        source_url=_url(source_url),
        source_published_at=source_published_at,
        note=why,
        created_at=now,
    )
    session.add(revision)
    _audit(session, event, revision, now)
    await session.flush()
    return revision


@dataclass
class ScheduledView:
    """One calendar entry as the calendar stood at the moment asked about."""

    event: ScheduledEvent
    current: ScheduledEventRevision
    issuer_name: str | None
    history: list[ScheduledEventRevision] = field(
        default_factory=list
    )  # oldest first, current last


async def list_scheduled(
    session: AsyncSession,
    *,
    as_of: datetime | None = None,
    window_from: datetime | None = None,
    window_to: datetime | None = None,
    expected_event_type: str | None = None,
    include_cancelled: bool = False,
    limit: int = 100,
    after: tuple[datetime, uuid.UUID] | None = None,
) -> list[ScheduledView]:
    """Entries by when they are scheduled (soonest first), each as its latest revision recorded by
    ``as_of`` (now when empty). An entry first recorded after ``as_of`` is not there. A window
    keeps the entries whose scheduled time overlaps it. Returns up to ``limit`` + 1 entries so a
    caller can tell whether there is a next page."""

    rev = ScheduledEventRevision
    latest = (
        select(rev.scheduled_event_id.label("event_id"), func.max(rev.revision_number).label("n"))
        .where(rev.observed_at <= as_of if as_of is not None else true())
        .group_by(rev.scheduled_event_id)
        .subquery()
    )
    statement = (
        select(ScheduledEvent, rev, Issuer.legal_name)
        .join(latest, latest.c.event_id == ScheduledEvent.scheduled_event_id)
        .join(
            rev,
            and_(rev.scheduled_event_id == latest.c.event_id, rev.revision_number == latest.c.n),
        )
        .outerjoin(Issuer, Issuer.issuer_id == ScheduledEvent.issuer_id)
    )
    if not include_cancelled:
        statement = statement.where(rev.status != ScheduleStatus.CANCELLED.value)
    if expected_event_type is not None:
        statement = statement.where(ScheduledEvent.expected_event_type == expected_event_type)
    if window_to is not None:
        statement = statement.where(rev.window_start <= window_to)
    if window_from is not None:
        statement = statement.where(func.coalesce(rev.window_end, rev.window_start) >= window_from)
    if after is not None:
        start, event_id = after
        statement = statement.where(
            or_(
                rev.window_start > start,
                and_(rev.window_start == start, ScheduledEvent.scheduled_event_id > event_id),
            )
        )
    rows = (
        await session.execute(
            statement.order_by(rev.window_start, ScheduledEvent.scheduled_event_id).limit(limit + 1)
        )
    ).all()
    views = [ScheduledView(event, current, name) for event, current, name in rows]
    if not views:
        return views
    history = (
        (
            await session.execute(
                select(rev)
                .where(
                    rev.scheduled_event_id.in_([v.event.scheduled_event_id for v in views]),
                    rev.observed_at <= as_of if as_of is not None else true(),
                )
                .order_by(rev.scheduled_event_id, rev.revision_number)
            )
        )
        .scalars()
        .all()
    )
    by_event: dict[uuid.UUID, list[ScheduledEventRevision]] = {}
    for revision in history:
        by_event.setdefault(revision.scheduled_event_id, []).append(revision)
    for view in views:
        view.history = by_event.get(view.event.scheduled_event_id, [])
    return views
