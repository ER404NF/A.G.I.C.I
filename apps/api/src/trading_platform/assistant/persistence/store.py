"""Reading and writing stored conversations and run audits (M10.43-M10.47, M10.64-M10.66).

Every method takes the user's id and every query filters by it, so one user's conversation, message
or run can never be read, changed or archived through another's session (M10.44); a conversation
that exists but belongs to someone else, or has been archived, is simply "not found". A conversation
is archived, not destroyed: nothing is deleted, the way a watchlist is archived (M3.12.6).

Only a COMPLETED turn adds to a conversation (the question and the verified answer, together, in
the same transaction as the run's audit). A turn that fails or is stopped leaves its audit but no
messages: the conversation holds exchanges the user actually received.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.assistant.persistence.models import (
    CONVERSATION_SCOPES,
    DEFAULT_TITLE,
    AiConversation,
    AiEvidence,
    AiMessage,
    AiRun,
    AiToolCall,
)
from trading_platform.assistant.runs import RunRecord

MAX_TITLE_CHARS = 120
DERIVED_TITLE_CHARS = 60
LIST_LIMIT = 50
HISTORY_MESSAGES = 12  # recent messages sent back to the model with a new question (M10.45)

_BLANKS = re.compile(r"\s+")
_MARKER = re.compile(r"\s*\[E\d+\]")


class ConversationNotFound(LookupError):
    """No such conversation for this user (it may exist for someone else, or be archived)."""


class InvalidConversation(ValueError):
    """A title or a binding the store will not accept."""


@dataclass(frozen=True)
class ConversationSummary:
    conversation_id: uuid.UUID
    title: str
    scope: str
    instrument_id: uuid.UUID | None
    as_of: datetime | None
    created_at: datetime
    updated_at: datetime
    message_count: int


@dataclass(frozen=True)
class StoredMessage:
    message_id: uuid.UUID
    seq: int
    role: Literal["user", "assistant"]
    content: str
    citations: list[dict[str, Any]] | None
    run_id: uuid.UUID | None
    created_at: datetime


@dataclass(frozen=True)
class ConversationDetail:
    summary: ConversationSummary
    messages: list[StoredMessage]


def clean_title(text: str) -> str:
    title = _BLANKS.sub(" ", text).strip()
    if not title:
        raise InvalidConversation("a title needs text")
    if len(title) > MAX_TITLE_CHARS:
        raise InvalidConversation(f"a title is at most {MAX_TITLE_CHARS} characters")
    return title


def derive_title(question: str) -> str:
    """The first words of the first question, on one line."""

    line = _BLANKS.sub(" ", question).strip()
    if len(line) <= DERIVED_TITLE_CHARS:
        return line or DEFAULT_TITLE
    return line[: DERIVED_TITLE_CHARS - 1].rstrip() + "…"


def history_text(role: Literal["user", "assistant"], content: str) -> str:
    """A stored message as it goes back to the model. An earlier answer's source markers mean
    nothing in a new run (the ids belong to the run that issued them), so they are removed, and an
    earlier answer is context, not evidence (M10.46)."""

    return _MARKER.sub("", content).strip() if role == "assistant" else content.strip()


def _utc(moment: datetime | None) -> datetime | None:
    """The database session reports times in its own zone; everything leaves here in UTC."""

    return None if moment is None else moment.astimezone(UTC)


def _required_utc(moment: datetime) -> datetime:
    return moment.astimezone(UTC)


def _summary(row: AiConversation, count: int) -> ConversationSummary:
    return ConversationSummary(
        conversation_id=row.conversation_id,
        title=row.title,
        scope=row.scope,
        instrument_id=row.instrument_id,
        as_of=_utc(row.as_of),
        created_at=_required_utc(row.created_at),
        updated_at=_required_utc(row.updated_at),
        message_count=count,
    )


def _message(row: AiMessage) -> StoredMessage:
    return StoredMessage(
        message_id=row.message_id,
        seq=row.seq,
        role=cast("Literal['user', 'assistant']", row.role),
        content=row.content,
        citations=row.citations,
        run_id=row.model_run_id,
        created_at=_required_utc(row.created_at),
    )


class ConversationStore:
    """The session is the caller's; nothing here commits."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        user_id: uuid.UUID,
        *,
        now: datetime,
        title: str | None = None,
        scope: str = "GLOBAL",
        instrument_id: uuid.UUID | None = None,
        as_of: datetime | None = None,
    ) -> ConversationSummary:
        if scope not in CONVERSATION_SCOPES:
            raise InvalidConversation(f"{scope!r} is not a conversation scope")
        if as_of is not None and as_of.tzinfo is None:
            raise InvalidConversation("as_of must include a time zone")
        bound = (
            (scope == "GLOBAL" and instrument_id is None and as_of is None)
            or (scope == "INSTRUMENT_BOUND" and instrument_id is not None and as_of is None)
            or (scope == "REPLAY_BOUND" and as_of is not None)
        )
        if not bound:
            raise InvalidConversation(f"a {scope} conversation does not fit that binding")
        row = AiConversation(
            conversation_id=uuid.uuid4(),
            user_id=user_id,
            title=DEFAULT_TITLE if title is None else clean_title(title),
            scope=scope,
            instrument_id=instrument_id,
            as_of=as_of,
            created_at=now,
            updated_at=now,
        )
        self._session.add(row)
        await self._session.flush()
        return _summary(row, 0)

    async def list_recent(
        self, user_id: uuid.UUID, *, limit: int = LIST_LIMIT
    ) -> list[ConversationSummary]:
        count = (
            select(func.count())
            .where(
                AiMessage.conversation_id == AiConversation.conversation_id,
                AiMessage.user_id == user_id,
            )
            .scalar_subquery()
        )
        rows = await self._session.execute(
            select(AiConversation, count)
            .where(AiConversation.user_id == user_id, AiConversation.archived_at.is_(None))
            .order_by(AiConversation.updated_at.desc(), AiConversation.conversation_id)
            .limit(limit)
        )
        return [_summary(row, n) for row, n in rows.all()]

    async def get(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> ConversationDetail:
        row = await self._owned(user_id, conversation_id)
        messages = await self._messages(user_id, conversation_id)
        return ConversationDetail(_summary(row, len(messages)), [_message(m) for m in messages])

    async def recent_messages(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID, *, limit: int = HISTORY_MESSAGES
    ) -> list[StoredMessage]:
        """The last ``limit`` messages, oldest first."""

        await self._owned(user_id, conversation_id)
        result = await self._session.execute(
            select(AiMessage)
            .where(AiMessage.user_id == user_id, AiMessage.conversation_id == conversation_id)
            .order_by(AiMessage.seq.desc())
            .limit(limit)
        )
        return [_message(m) for m in reversed(result.scalars().all())]

    async def binding(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> ConversationSummary:
        """The conversation's scope and what it is bound to (without its messages)."""

        row = await self._owned(user_id, conversation_id)
        return _summary(row, 0)

    async def rename(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID, title: str, *, now: datetime
    ) -> ConversationSummary:
        row = await self._owned(user_id, conversation_id)
        row.title = clean_title(title)
        row.updated_at = now
        await self._session.flush()
        return _summary(row, len(await self._messages(user_id, conversation_id)))

    async def archive(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID, *, now: datetime
    ) -> None:
        row = await self._owned(user_id, conversation_id)
        row.archived_at = now
        await self._session.flush()

    async def append_exchange(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        *,
        run_id: uuid.UUID,
        question: str,
        answer: str,
        citations: list[dict[str, Any]],
        now: datetime,
    ) -> None:
        """The question and the answer a run produced, in order, as the conversation's next two
        messages. The conversation row is locked so two turns at once cannot take the same place."""

        row = await self._owned(user_id, conversation_id, lock=True)
        last = await self._session.scalar(
            select(func.coalesce(func.max(AiMessage.seq), 0)).where(
                AiMessage.conversation_id == conversation_id, AiMessage.user_id == user_id
            )
        )
        seq = int(last or 0)
        self._session.add_all(
            [
                AiMessage(
                    conversation_id=conversation_id,
                    user_id=user_id,
                    seq=seq + 1,
                    role="user",
                    content=question,
                    created_at=now,
                ),
                AiMessage(
                    conversation_id=conversation_id,
                    user_id=user_id,
                    seq=seq + 2,
                    role="assistant",
                    content=answer,
                    citations=citations,
                    model_run_id=run_id,
                    created_at=now,
                ),
            ]
        )
        if row.title == DEFAULT_TITLE:
            row.title = derive_title(question)
        row.updated_at = now
        await self._session.flush()

    async def save_run(self, record: RunRecord) -> None:
        """The audit of one run: the run, each tool call and what the model was shown to cite."""

        finished = record.finished_at
        usage = record.usage
        self._session.add(
            AiRun(
                run_id=record.run_id,
                user_id=record.user_id,
                conversation_id=record.conversation_id,
                provider=record.provider,
                model=record.model,
                prompt_version=record.prompt_version,
                tool_registry_version=record.registry_version,
                tool_registry_fingerprint=record.registry_fingerprint,
                retrieval_version=None,
                context_snapshot=record.context_snapshot,
                as_of=record.as_of,
                started_at=record.started_at,
                completed_at=finished,
                status=record.status.value if record.status else "FAILED",
                error_code=record.error_code,
                rounds=record.rounds,
                tools_offered=list(record.tools_offered),
                reported_models=list(record.reported_models),
                regenerations=record.regenerations,
                insufficient_evidence=record.insufficient_evidence,
                history_dropped=record.history_dropped,
                results_omitted=record.results_omitted,
                input_token_count=None if usage is None else usage.prompt_tokens,
                output_token_count=None if usage is None else usage.completion_tokens,
                latency_ms=(
                    None
                    if finished is None
                    else max(0, int((finished - record.started_at).total_seconds() * 1000))
                ),
            )
        )
        await self._session.flush()  # the calls and the evidence point at the run
        for seq, entry in enumerate(record.tool_trace, 1):
            self._session.add(
                AiToolCall(
                    run_id=record.run_id,
                    seq=seq,
                    provider_call_id=entry.call_id,
                    tool_name=entry.tool,
                    tool_version=entry.tool_version,
                    arguments_hash=entry.arguments_sha256,
                    started_at=entry.started_at or record.started_at,
                    duration_ms=entry.duration_ms,
                    ok=entry.ok,
                    reason=entry.reason,
                    details=list(entry.details),
                    result_bytes=entry.result_bytes,
                    result_hash=entry.result_sha256,
                    evidence_ids=list(entry.evidence_ids),
                )
            )
        for position, item in enumerate(record.evidence, 1):
            self._session.add(
                AiEvidence(
                    run_id=record.run_id,
                    evidence_id=item.evidence_id,
                    position=position,
                    provider_call_id=item.call_id,
                    tool_name=item.tool,
                    source_type=item.source_type,
                    source_object_id=item.source_object_id,
                    title=item.title,
                    publisher=item.publisher,
                    source_url=item.source_url,
                    locator=item.locator,
                    published_at=item.published_at,
                    first_observed_at=item.first_observed_at,
                    sha256=item.sha256,
                    as_of=record.as_of,
                )
            )
        await self._session.flush()

    # -- internals ---------------------------------------------------------------------------

    async def _owned(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID, *, lock: bool = False
    ) -> AiConversation:
        query = select(AiConversation).where(
            AiConversation.conversation_id == conversation_id,
            AiConversation.user_id == user_id,
            AiConversation.archived_at.is_(None),
        )
        if lock:
            # NO KEY UPDATE: it excludes another appender but not the key-share lock a run or
            # message insert takes on this row through its foreign key (FOR UPDATE would deadlock)
            query = query.with_for_update(key_share=True)
        row = (await self._session.execute(query)).scalar_one_or_none()
        if row is None:
            raise ConversationNotFound(str(conversation_id))
        return row

    async def _messages(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> list[AiMessage]:
        result = await self._session.execute(
            select(AiMessage)
            .where(AiMessage.user_id == user_id, AiMessage.conversation_id == conversation_id)
            .order_by(AiMessage.seq)
        )
        return list(result.scalars().all())
