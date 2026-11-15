"""The scheduled-events calendar, read only (M9.22, M9.36). Owner-only.

``GET /api/v1/scheduled-events`` lists what is going to happen (an FOMC meeting, a CPI release, a
known earnings date, a KAP expected reporting window), soonest first, each entry as the calendar
stood at the moment asked about.

Point in time (M9.14, M9.22): ``as_of`` alone means "what the calendar said then". An entry first
recorded after that moment is not there, and an entry that was later moved or cancelled is shown as
it was then. A revision is stamped with the moment this system recorded it and cannot be earlier.
Paged by cursor, never by offset.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.utc import UtcDatetime
from trading_platform.auth.dependencies import require_owner
from trading_platform.db.models.user import User
from trading_platform.news.models import ScheduledEventRevision
from trading_platform.news.schedule import ScheduledView, list_scheduled
from trading_platform.news.taxonomy import EventType, SchedulePrecision, ScheduleStatus

router = APIRouter(tags=["scheduled-events"])

DEFAULT_LIMIT = 100
MAX_LIMIT = 200
NOTE = (
    "Each entry is the calendar as this system had recorded it by `as_of` (now when empty). A "
    "revision is stamped with the moment it was recorded and never earlier, so a past view does "
    "not contain a move or a cancellation that was recorded afterwards. Times are UTC."
)


class ScheduledRevisionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision_number: int
    # when this system recorded it: the earliest a view can show it
    observed_at: UtcDatetime
    window_start: UtcDatetime
    # empty for an exact moment; later than `window_start` for a window
    window_end: UtcDatetime | None
    time_precision: SchedulePrecision
    status: ScheduleStatus
    # where the schedule comes from, in the words of the person who recorded it
    basis: str
    source_url: str | None
    # when the publisher says it published the schedule: a claim, not when this system learned it
    source_published_at: UtcDatetime | None
    note: str | None


class ScheduledEventOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scheduled_event_id: uuid.UUID
    calendar_key: str
    title: str
    expected_event_type: EventType | None
    issuer_id: uuid.UUID | None
    issuer_name: str | None
    # the first time this system recorded the entry
    first_recorded_at: UtcDatetime
    current: ScheduledRevisionOut
    # every revision recorded by `as_of`, oldest first; the last one is `current`
    history: list[ScheduledRevisionOut]


class ScheduledEventsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scheduled_events: list[ScheduledEventOut]
    next_cursor: str | None
    as_of: UtcDatetime | None
    note: str = NOTE


def _revision_out(revision: ScheduledEventRevision) -> ScheduledRevisionOut:
    return ScheduledRevisionOut(
        revision_number=revision.revision_number,
        observed_at=revision.observed_at,
        window_start=revision.window_start,
        window_end=revision.window_end,
        time_precision=SchedulePrecision(revision.time_precision),
        status=ScheduleStatus(revision.status),
        basis=revision.basis,
        source_url=revision.source_url,
        source_published_at=revision.source_published_at,
        note=revision.note,
    )


def _out(view: ScheduledView) -> ScheduledEventOut:
    history = [_revision_out(r) for r in view.history] or [_revision_out(view.current)]
    return ScheduledEventOut(
        scheduled_event_id=view.event.scheduled_event_id,
        calendar_key=view.event.calendar_key,
        title=view.event.title,
        expected_event_type=(
            EventType(view.event.expected_event_type) if view.event.expected_event_type else None
        ),
        issuer_id=view.event.issuer_id,
        issuer_name=view.issuer_name,
        first_recorded_at=(view.history[0] if view.history else view.current).observed_at,
        current=_revision_out(view.current),
        history=history,
    )


def encode_cursor(start: datetime, scheduled_event_id: uuid.UUID) -> str:
    payload = json.dumps([start.astimezone(UTC).isoformat(), str(scheduled_event_id)])
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        start, scheduled_event_id = json.loads(base64.urlsafe_b64decode(padded))
        moment = datetime.fromisoformat(start)
        if moment.tzinfo is None:
            raise ValueError("no time zone")
        return moment, uuid.UUID(scheduled_event_id)
    except (ValueError, TypeError, binascii.Error, json.JSONDecodeError) as exc:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, "`cursor` is not a cursor this API issued."
        ) from exc


def _require_zone(**values: datetime | None) -> None:
    for name, value in values.items():
        if value is not None and value.tzinfo is None:
            raise ApiError(ErrorCode.VALIDATION_ERROR, f"`{name}` must include a time zone.")


@router.get("/scheduled-events", response_model=ScheduledEventsResponse)
async def get_scheduled_events(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    window_from: Annotated[datetime | None, Query(alias="from")] = None,
    window_to: Annotated[datetime | None, Query(alias="to")] = None,
    as_of: datetime | None = None,
    event_type: EventType | None = None,
    include_cancelled: bool = False,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=300)] = None,
) -> ScheduledEventsResponse:
    _require_zone(**{"from": window_from, "to": window_to, "as_of": as_of})
    if window_from and window_to and window_from > window_to:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`from` must not be after `to`.")
    after = decode_cursor(cursor) if cursor else None
    views = await list_scheduled(
        session,
        as_of=as_of,
        window_from=window_from,
        window_to=window_to,
        expected_event_type=event_type.value if event_type else None,
        include_cancelled=include_cancelled,
        limit=limit,
        after=after,
    )
    page = views[:limit]
    next_cursor = (
        encode_cursor(page[-1].current.window_start, page[-1].event.scheduled_event_id)
        if len(views) > limit and page
        else None
    )
    return ScheduledEventsResponse(
        scheduled_events=[_out(v) for v in page], next_cursor=next_cursor, as_of=as_of
    )
