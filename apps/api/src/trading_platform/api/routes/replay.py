"""Replay, read only (M9.28). Owner-only.

``GET /api/v1/replay`` walks the events in the order this system came to know them: each event
when it first became known, each later change to the item behind it, each link added or retracted.
A reader follows ``next_cursor`` to the end; the order is total and stable, so two readers see the
same sequence and a reader that stops can resume exactly where it was. See ``news/replay.py``.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.utc import UtcDatetime
from trading_platform.auth.dependencies import require_owner
from trading_platform.db.models.user import User
from trading_platform.news.replay import NOTE, RANK, Entry, Kind, Position, replay

router = APIRouter(tags=["replay"])

DEFAULT_LIMIT = 100
MAX_LIMIT = 500


class ReplayLinkOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    link_id: uuid.UUID
    entity_type: Literal["ISSUER", "INSTRUMENT"]
    issuer_id: uuid.UUID | None
    instrument_id: uuid.UUID | None
    name: str
    method: str
    matched_value: str | None
    note: str | None


class EventKnownOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["EVENT_KNOWN"]
    available_at: UtcDatetime
    event_id: uuid.UUID
    event_type: str
    event_time: UtcDatetime | None
    confidence: str
    classification_rule: str | None
    # the headline and status as they stood at this moment, not as they stand now
    headline: str | None
    source_name: str | None
    source_url: str | None
    source_status: str | None
    entities: list[ReplayLinkOut]


class EventUpdatedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["EVENT_UPDATED"]
    available_at: UtcDatetime
    event_id: uuid.UUID
    news_id: uuid.UUID
    revision_number: int
    headline: str
    status: str
    basis: str
    note: str | None


class LinkAddedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["LINK_ADDED"]
    available_at: UtcDatetime
    event_id: uuid.UUID
    link: ReplayLinkOut


class LinkRetractedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["LINK_RETRACTED"]
    available_at: UtcDatetime
    event_id: uuid.UUID
    link: ReplayLinkOut
    retraction_note: str | None


ReplayEntryOut = Annotated[
    EventKnownOut | EventUpdatedOut | LinkAddedOut | LinkRetractedOut, Field(discriminator="kind")
]


class ReplayResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entries: list[ReplayEntryOut]
    next_cursor: str | None
    window_from: UtcDatetime | None
    window_to: UtcDatetime | None
    note: str = NOTE


def _encode(position: Position) -> str:
    payload = json.dumps([position.at.astimezone(UTC).isoformat(), position.rank, position.ref])
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")


def _decode(cursor: str) -> Position:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        at, rank, ref = json.loads(base64.urlsafe_b64decode(padded))
        if rank not in RANK.values() or not isinstance(ref, str):
            raise ValueError("bad cursor")
        return Position(datetime.fromisoformat(at), int(rank), ref)
    except (ValueError, TypeError, binascii.Error, json.JSONDecodeError) as exc:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, "`cursor` is not a cursor this API issued."
        ) from exc


def _link(data: dict[str, object]) -> ReplayLinkOut:
    return ReplayLinkOut(
        link_id=data["link_id"],  # type: ignore[arg-type]
        entity_type=data["entity_type"],  # type: ignore[arg-type]
        issuer_id=data["issuer_id"],  # type: ignore[arg-type]
        instrument_id=data["instrument_id"],  # type: ignore[arg-type]
        name=str(data["name"]),
        method=str(data["method"]),
        matched_value=data["matched_value"],  # type: ignore[arg-type]
        note=data["note"],  # type: ignore[arg-type]
    )


def _out(entry: Entry) -> ReplayEntryOut:
    d = entry.data
    if entry.kind is Kind.EVENT_KNOWN:
        return EventKnownOut(
            kind="EVENT_KNOWN",
            available_at=entry.at,
            event_id=entry.event_id,
            event_type=d["event_type"],
            event_time=d["event_time"],
            confidence=d["confidence"],
            classification_rule=d["classification_rule"],
            headline=d["headline"],
            source_name=d["source_name"],
            source_url=d["source_url"],
            source_status=d["source_status"],
            entities=[_link(x) for x in d["entities"]],
        )
    if entry.kind is Kind.EVENT_UPDATED:
        return EventUpdatedOut(
            kind="EVENT_UPDATED",
            available_at=entry.at,
            event_id=entry.event_id,
            news_id=d["news_id"],
            revision_number=d["revision_number"],
            headline=d["headline"],
            status=d["status"],
            basis=d["basis"],
            note=d["note"],
        )
    if entry.kind is Kind.LINK_ADDED:
        return LinkAddedOut(
            kind="LINK_ADDED", available_at=entry.at, event_id=entry.event_id, link=_link(d)
        )
    return LinkRetractedOut(
        kind="LINK_RETRACTED",
        available_at=entry.at,
        event_id=entry.event_id,
        link=_link(d),
        retraction_note=d.get("retraction_note"),
    )


@router.get("/replay", response_model=ReplayResponse)
async def get_replay(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    window_from: Annotated[datetime | None, Query(alias="from")] = None,
    window_to: Annotated[datetime | None, Query(alias="to")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=300)] = None,
) -> ReplayResponse:
    for name, value in (("from", window_from), ("to", window_to)):
        if value is not None and value.tzinfo is None:
            raise ApiError(ErrorCode.VALIDATION_ERROR, f"`{name}` must include a time zone.")
    if window_from and window_to and window_from > window_to:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`from` must not be after `to`.")
    after = _decode(cursor) if cursor else None
    # one more than asked for tells whether there is a next page without a second query
    entries = await replay(session, start=window_from, end=window_to, after=after, limit=limit + 1)
    page = entries[:limit]
    next_cursor = _encode(page[-1].position) if len(entries) > limit and page else None
    return ReplayResponse(
        entries=[_out(e) for e in page],
        next_cursor=next_cursor,
        window_from=window_from,
        window_to=window_to,
    )
