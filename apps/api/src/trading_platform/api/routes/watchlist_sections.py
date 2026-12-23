"""Watchlist sections and market notes (owner only; every change also needs CSRF).

Sections only group how a watchlist is shown; they never add, remove or reorder its items. Market
notes are short remarks beside the watchlist: the owner's own, or (later) the news agent's, each
agent note citing the article it rests on. Dismissing a note hides it and deletes nothing.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.utc import UtcDatetime
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.core.clock import Clock
from trading_platform.db.models.user import User
from trading_platform.watchlists.models import MarketNote
from trading_platform.watchlists.sections import (
    NAME_MAX,
    NOTE_MAX,
    SECTIONS_MAX,
    Layout,
    NoteService,
    SectionConflict,
    SectionError,
    SectionService,
)

router = APIRouter(prefix="/watchlists/{watchlist_id}/sections", tags=["watchlists"])
notes_router = APIRouter(prefix="/market-notes", tags=["watchlists"])

Owner = Annotated[User, Depends(require_owner)]
Session = Annotated[AsyncSession, Depends(get_db)]
Now = Annotated[Clock, Depends(get_clock)]
Csrf = Depends(require_csrf)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SectionName(_Body):
    name: str = Field(min_length=1, max_length=400)  # the 1-60 character rule is the service's


class SectionOrder(_Body):
    section_ids: list[uuid.UUID] = Field(max_length=100)


class Assign(_Body):
    instrument_id: uuid.UUID
    section_id: uuid.UUID | None  # null puts it back with the unsectioned ones


class SectionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_id: uuid.UUID
    name: str
    position: int
    instrument_ids: list[uuid.UUID]


class SectionLayoutOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sections: list[SectionOut]
    unsectioned_instrument_ids: list[uuid.UUID]
    max_sections: int
    max_name_length: int


class NoteCreate(_Body):
    text: str = Field(min_length=1, max_length=NOTE_MAX)
    instrument_id: uuid.UUID | None = None


class DismissSet(_Body):
    dismissed: bool


class NoteOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note_id: uuid.UUID
    text: str
    source: Literal["OWNER", "NEWS_AGENT"]
    instrument_id: uuid.UUID | None
    news_id: uuid.UUID | None
    created_at: UtcDatetime
    dismissed: bool


class NoteList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notes: list[NoteOut]


def _translate(exc: SectionError) -> ApiError:
    if isinstance(exc, SectionConflict):
        return ApiError(ErrorCode.CONFLICT, str(exc))
    code = (
        ErrorCode.RESOURCE_NOT_FOUND
        if str(exc).startswith("unknown")
        else ErrorCode.VALIDATION_ERROR
    )
    return ApiError(code, str(exc))


def _layout(layout: Layout) -> SectionLayoutOut:
    return SectionLayoutOut(
        sections=[
            SectionOut(
                section_id=s.section_id,
                name=s.name,
                position=s.sort_order,
                instrument_ids=list(s.instrument_ids),
            )
            for s in layout.sections
        ],
        unsectioned_instrument_ids=list(layout.unsectioned),
        max_sections=SECTIONS_MAX,
        max_name_length=NAME_MAX,
    )


@router.get("", response_model=SectionLayoutOut)
async def get_sections(watchlist_id: uuid.UUID, owner: Owner, session: Session) -> SectionLayoutOut:
    try:
        return _layout(await SectionService(session).layout(owner.id, watchlist_id))
    except SectionError as exc:
        raise _translate(exc) from None


@router.post(
    "", response_model=SectionLayoutOut, status_code=status.HTTP_201_CREATED, dependencies=[Csrf]
)
async def create_section(
    watchlist_id: uuid.UUID, body: SectionName, owner: Owner, session: Session
) -> SectionLayoutOut:
    try:
        out = _layout(await SectionService(session).create(owner.id, watchlist_id, body.name))
    except SectionError as exc:
        raise _translate(exc) from None
    await session.commit()
    return out


@router.post("/reorder", response_model=SectionLayoutOut, dependencies=[Csrf])
async def reorder_sections(
    watchlist_id: uuid.UUID, body: SectionOrder, owner: Owner, session: Session
) -> SectionLayoutOut:
    try:
        out = _layout(
            await SectionService(session).reorder(owner.id, watchlist_id, body.section_ids)
        )
    except SectionError as exc:
        raise _translate(exc) from None
    await session.commit()
    return out


@router.put("/assign", response_model=SectionLayoutOut, dependencies=[Csrf])
async def assign_instrument(
    watchlist_id: uuid.UUID, body: Assign, owner: Owner, session: Session
) -> SectionLayoutOut:
    try:
        out = _layout(
            await SectionService(session).assign(
                owner.id, watchlist_id, body.instrument_id, body.section_id
            )
        )
    except SectionError as exc:
        raise _translate(exc) from None
    await session.commit()
    return out


@router.patch("/{section_id}", response_model=SectionLayoutOut, dependencies=[Csrf])
async def rename_section(
    watchlist_id: uuid.UUID,
    section_id: uuid.UUID,
    body: SectionName,
    owner: Owner,
    session: Session,
) -> SectionLayoutOut:
    try:
        out = _layout(
            await SectionService(session).rename(owner.id, watchlist_id, section_id, body.name)
        )
    except SectionError as exc:
        raise _translate(exc) from None
    await session.commit()
    return out


@router.delete("/{section_id}", response_model=SectionLayoutOut, dependencies=[Csrf])
async def delete_section(
    watchlist_id: uuid.UUID, section_id: uuid.UUID, owner: Owner, session: Session
) -> SectionLayoutOut:
    """Removes the grouping only; its instruments stay in the watchlist, unsectioned."""

    try:
        out = _layout(await SectionService(session).delete(owner.id, watchlist_id, section_id))
    except SectionError as exc:
        raise _translate(exc) from None
    await session.commit()
    return out


def _note(row: MarketNote) -> NoteOut:
    return NoteOut(
        note_id=row.note_id,
        text=row.text,
        source=row.source,  # type: ignore[arg-type]
        instrument_id=row.instrument_id,
        news_id=row.news_id,
        created_at=row.created_at,
        dismissed=row.dismissed_at is not None,
    )


@notes_router.get("", response_model=NoteList)
async def list_notes(
    owner: Owner,
    session: Session,
    dismissed: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> NoteList:
    rows = await NoteService(session).notes(owner.id, dismissed=dismissed, limit=limit)
    return NoteList(notes=[_note(r) for r in rows])


@notes_router.post(
    "", response_model=NoteOut, status_code=status.HTTP_201_CREATED, dependencies=[Csrf]
)
async def create_note(body: NoteCreate, owner: Owner, session: Session, clock: Now) -> NoteOut:
    try:
        row = await NoteService(session).add_owner_note(
            owner.id, body.text, instrument_id=body.instrument_id, now=clock.now()
        )
    except SectionError as exc:
        raise _translate(exc) from None
    out = _note(row)
    await session.commit()
    return out


@notes_router.put("/{note_id}/dismissed", response_model=NoteOut, dependencies=[Csrf])
async def set_dismissed(
    note_id: uuid.UUID, body: DismissSet, owner: Owner, session: Session, clock: Now
) -> NoteOut:
    try:
        row = await NoteService(session).set_dismissed(
            owner.id, note_id, body.dismissed, now=clock.now()
        )
    except SectionError as exc:
        raise _translate(exc) from None
    out = _note(row)
    await session.commit()
    return out
