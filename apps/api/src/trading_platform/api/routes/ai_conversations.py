"""``/api/v1/ai/conversations``: the user's stored conversations with the assistant (M10.43-M10.47).

Owner-only; every mutation also requires CSRF. Every call is scoped by the signed-in user's id, so a
conversation id that belongs to someone else, or has been archived, behaves exactly like one that
never existed (404, nothing read, nothing changed): M10.44. A conversation is created empty and
fills as turns complete (``POST /ai/turn`` with its id); deleting archives it, and nothing is
destroyed. Titles are the user's words; messages come back as stored, with the citations the
user was shown (built by the server from the evidence ledger, never from the model's text).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.routes.ai import Moment
from trading_platform.assistant.persistence.store import (
    ConversationDetail,
    ConversationNotFound,
    ConversationStore,
    ConversationSummary,
    InvalidConversation,
    StoredMessage,
)
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.core.clock import Clock
from trading_platform.db.models.user import User
from trading_platform.instruments.models import Instrument

router = APIRouter(prefix="/ai/conversations", tags=["ai"])

Owner = Annotated[User, Depends(require_owner)]
Session = Annotated[AsyncSession, Depends(get_db)]
Now = Annotated[Clock, Depends(get_clock)]
Csrf = Depends(require_csrf)

_TITLE_INPUT_CAP = 400  # generous transport cap; the store's 120 characters is the policy


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConversationCreate(_Body):
    title: str | None = Field(default=None, max_length=_TITLE_INPUT_CAP)
    scope: Literal["GLOBAL", "INSTRUMENT_BOUND", "REPLAY_BOUND"] = "GLOBAL"
    instrument_id: uuid.UUID | None = None
    as_of: Moment | None = None


class ConversationRename(_Body):
    title: str = Field(min_length=1, max_length=_TITLE_INPUT_CAP)


class ConversationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_id: uuid.UUID
    title: str
    scope: Literal["GLOBAL", "INSTRUMENT_BOUND", "REPLAY_BOUND"]
    instrument_id: uuid.UUID | None
    as_of: datetime | None
    created_at: datetime
    updated_at: datetime
    message_count: int


class ConversationList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversations: list[ConversationOut]


class CitationOut(BaseModel):
    """A citation exactly as the stream sent it (``citation_to_dict``)."""

    model_config = ConfigDict(extra="forbid")

    citation_id: str
    evidence_id: str
    source_type: str
    source_object_id: str
    source_url: str | None
    locator: str | None
    title: str | None
    publisher: str | None
    published_at: str | None
    first_observed_at: str | None


class MessageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_id: uuid.UUID
    seq: int
    role: Literal["user", "assistant"]
    content: str
    citations: list[CitationOut] | None
    run_id: uuid.UUID | None
    created_at: datetime


class ConversationDetailOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation: ConversationOut
    messages: list[MessageOut]


def _conversation(summary: ConversationSummary) -> ConversationOut:
    return ConversationOut(
        conversation_id=summary.conversation_id,
        title=summary.title,
        scope=summary.scope,  # type: ignore[arg-type]  # the table's check constraint keeps it so
        instrument_id=summary.instrument_id,
        as_of=summary.as_of,
        created_at=summary.created_at,
        updated_at=summary.updated_at,
        message_count=summary.message_count,
    )


def _message(message: StoredMessage) -> MessageOut:
    citations: list[dict[str, Any]] | None = message.citations
    return MessageOut(
        message_id=message.message_id,
        seq=message.seq,
        role=message.role,
        content=message.content,
        citations=None if citations is None else [CitationOut(**c) for c in citations],
        run_id=message.run_id,
        created_at=message.created_at,
    )


def _detail(detail: ConversationDetail) -> ConversationDetailOut:
    return ConversationDetailOut(
        conversation=_conversation(detail.summary),
        messages=[_message(m) for m in detail.messages],
    )


@asynccontextmanager
async def _translated() -> AsyncIterator[None]:
    """Store errors -> the error envelope. Another user's conversation is a missing one."""

    try:
        yield
    except ConversationNotFound as exc:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Conversation not found.") from exc
    except InvalidConversation as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc


@router.get("", response_model=ConversationList)
async def list_conversations(owner: Owner, session: Session) -> ConversationList:
    rows = await ConversationStore(session).list_recent(owner.id)
    return ConversationList(conversations=[_conversation(r) for r in rows])


@router.post(
    "", response_model=ConversationOut, status_code=status.HTTP_201_CREATED, dependencies=[Csrf]
)
async def create_conversation(
    body: ConversationCreate, owner: Owner, session: Session, clock: Now
) -> ConversationOut:
    async with _translated():
        if (
            body.instrument_id is not None
            and await session.get(Instrument, body.instrument_id) is None
        ):
            raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Instrument not found.")
        summary = await ConversationStore(session).create(
            owner.id,
            now=clock.now(),
            title=body.title,
            scope=body.scope,
            instrument_id=body.instrument_id,
            as_of=body.as_of,
        )
        await session.commit()
    return _conversation(summary)


@router.get("/{conversation_id}", response_model=ConversationDetailOut)
async def get_conversation(
    conversation_id: uuid.UUID, owner: Owner, session: Session
) -> ConversationDetailOut:
    async with _translated():
        return _detail(await ConversationStore(session).get(owner.id, conversation_id))


@router.patch("/{conversation_id}", response_model=ConversationOut, dependencies=[Csrf])
async def rename_conversation(
    conversation_id: uuid.UUID,
    body: ConversationRename,
    owner: Owner,
    session: Session,
    clock: Now,
) -> ConversationOut:
    async with _translated():
        summary = await ConversationStore(session).rename(
            owner.id, conversation_id, body.title, now=clock.now()
        )
        await session.commit()
    return _conversation(summary)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Csrf])
async def archive_conversation(
    conversation_id: uuid.UUID, owner: Owner, session: Session, clock: Now
) -> Response:
    """Archives (M3.12.6 style): the conversation leaves the user's list; nothing is destroyed."""

    async with _translated():
        await ConversationStore(session).archive(owner.id, conversation_id, now=clock.now())
        await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
