"""The assistant's tables: conversations, messages, runs, tool calls and the evidence of a run.

A conversation belongs to one user and every query filters by that user (M10.44). A message is the
text of one side of an exchange; the evidence a message rests on is kept apart, with the run
(M10.43). A run is the audit of one turn: which assistant ran (provider, model, prompt and tool
registry versions), what it was given (the context snapshot, the point-in-time constraint), what it
did (rounds, tool calls, tokens) and how it ended; its evidence rows say what the model was shown
to cite, with hashes, so an answer can be traced back later (M10.64-M10.66).

Hidden reasoning has no column (M10.54): the model's reasoning never reaches the application, and
nothing here could hold it. Raw tool arguments are kept as a hash; the question, the answer and the
citations are in ``ai_messages`` and nowhere else.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from trading_platform.db.base import Base

CONVERSATION_SCOPES = ("GLOBAL", "INSTRUMENT_BOUND", "REPLAY_BOUND")
MESSAGE_ROLES = ("user", "assistant")
RUN_STATUSES = ("COMPLETED", "FAILED", "CANCELLED")
DEFAULT_TITLE = "New conversation"


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


class AiConversation(Base):
    """M10.43, M10.47: a user's private conversation, global or bound to an instrument or replay.

    An instrument-bound conversation stores which instrument it is about, never a price snapshot;
    each turn captures its own context (``ai_runs.context_snapshot``)."""

    __tablename__ = "ai_conversations"
    __table_args__ = (
        CheckConstraint(_in("scope", CONVERSATION_SCOPES), name="scope_valid"),
        CheckConstraint("btrim(title) <> ''", name="has_title"),
        CheckConstraint(
            "(scope = 'GLOBAL' AND instrument_id IS NULL AND as_of IS NULL)"
            " OR (scope = 'INSTRUMENT_BOUND' AND instrument_id IS NOT NULL AND as_of IS NULL)"
            " OR (scope = 'REPLAY_BOUND' AND as_of IS NOT NULL)",
            name="scope_matches_binding",
        ),
        # lets a child row point at the conversation AND its user, so a message or a run can never
        # belong to a different user than its conversation, whatever the application does (M10.44)
        UniqueConstraint(
            "conversation_id", "user_id", name="uq_ai_conversations_conversation_user"
        ),
        Index(
            "ix_ai_conversations_user_recent",
            "user_id",
            "updated_at",
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(Text, default=DEFAULT_TITLE)
    scope: Mapped[str] = mapped_column(Text, default="GLOBAL")
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("instruments.instrument_id"), default=None
    )
    as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class AiRun(Base):
    """M10.64: the audit of one turn. Written once, when the turn ends, however it ends."""

    __tablename__ = "ai_runs"
    __table_args__ = (
        CheckConstraint(_in("status", RUN_STATUSES), name="status_valid"),
        CheckConstraint("rounds >= 0", name="rounds_not_negative"),
        UniqueConstraint("run_id", "user_id", name="uq_ai_runs_run_user"),
        ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["ai_conversations.conversation_id", "ai_conversations.user_id"],
            name="fk_ai_runs_conversation_user",
        ),
        Index("ix_ai_runs_user_started", "user_id", "started_at"),
        Index("ix_ai_runs_conversation", "conversation_id"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    tool_registry_version: Mapped[str] = mapped_column(Text)
    tool_registry_fingerprint: Mapped[str] = mapped_column(Text)
    retrieval_version: Mapped[str | None] = mapped_column(Text, default=None)
    # the chart the server built for this turn and the point-in-time constraint (M10.47, M10.66)
    # no snapshot is SQL NULL, never the JSON value null (which a plain JSONB column would store)
    context_snapshot: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), default=None
    )
    as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    status: Mapped[str] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text, default=None)
    rounds: Mapped[int] = mapped_column(Integer, default=0)
    tools_offered: Mapped[list[str]] = mapped_column(JSONB)
    # the model names the provider reported answering (M10.57); empty when it never said
    reported_models: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    regenerations: Mapped[int] = mapped_column(Integer, default=0)
    insufficient_evidence: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    history_dropped: Mapped[int] = mapped_column(Integer, default=0)
    results_omitted: Mapped[int] = mapped_column(Integer, default=0)
    input_token_count: Mapped[int | None] = mapped_column(Integer, default=None)
    output_token_count: Mapped[int | None] = mapped_column(Integer, default=None)
    latency_ms: Mapped[int | None] = mapped_column(Integer, default=None)


class AiMessage(Base):
    """M10.43: one message of a conversation, in order (``seq``). Assistant messages carry the
    citations the user was shown, as the server built them, and the run that produced them."""

    __tablename__ = "ai_messages"
    __table_args__ = (
        CheckConstraint(_in("role", MESSAGE_ROLES), name="role_valid"),
        CheckConstraint("btrim(content) <> ''", name="has_content"),
        CheckConstraint("seq >= 1", name="seq_positive"),
        CheckConstraint(
            "role = 'assistant' OR citations IS NULL", name="citations_only_on_answers"
        ),
        UniqueConstraint("conversation_id", "seq", name="uq_ai_messages_conversation_seq"),
        ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["ai_conversations.conversation_id", "ai_conversations.user_id"],
            name="fk_ai_messages_conversation_user",
        ),
        ForeignKeyConstraint(
            ["model_run_id", "user_id"],
            ["ai_runs.run_id", "ai_runs.user_id"],
            name="fk_ai_messages_run_user",
        ),
        Index("ix_ai_messages_user_conversation", "user_id", "conversation_id"),
    )

    message_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    # repeated from the conversation so that every read can filter by the user directly (M10.44)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    seq: Mapped[int] = mapped_column(BigInteger)
    role: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    citations: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True), default=None
    )
    model_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AiToolCall(Base):
    """M10.65: one tool call of a run. The arguments are kept as a hash (they may name private
    things), the result as a hash and a size; ``evidence_ids`` are the ids the result carried."""

    __tablename__ = "ai_tool_calls"
    __table_args__ = (
        CheckConstraint("seq >= 1", name="seq_positive"),
        UniqueConstraint("run_id", "seq", name="uq_ai_tool_calls_run_seq"),
        Index("ix_ai_tool_calls_run", "run_id"),
    )

    tool_call_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ai_runs.run_id"))
    seq: Mapped[int] = mapped_column(Integer)
    provider_call_id: Mapped[str] = mapped_column(Text)
    tool_name: Mapped[str] = mapped_column(Text)
    tool_version: Mapped[str | None] = mapped_column(Text, default=None)
    arguments_hash: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[float] = mapped_column(Float)
    ok: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str | None] = mapped_column(Text, default=None)
    details: Mapped[list[str]] = mapped_column(JSONB)
    result_bytes: Mapped[int] = mapped_column(Integer)
    result_hash: Mapped[str | None] = mapped_column(Text, default=None)
    evidence_ids: Mapped[list[str]] = mapped_column(JSONB)


class AiEvidence(Base):
    """M10.66: what the model was shown to cite in a run, with a hash of each thing as shown, the
    time it was published and first seen, and the point-in-time constraint of the run."""

    __tablename__ = "ai_evidence"
    __table_args__ = (
        CheckConstraint("position >= 1", name="position_positive"),
        UniqueConstraint("run_id", "position", name="uq_ai_evidence_run_position"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ai_runs.run_id"), primary_key=True)
    evidence_id: Mapped[str] = mapped_column(Text, primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    provider_call_id: Mapped[str] = mapped_column(Text)
    tool_name: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(Text)
    source_object_id: Mapped[str] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text, default=None)
    publisher: Mapped[str | None] = mapped_column(Text, default=None)
    source_url: Mapped[str | None] = mapped_column(Text, default=None)
    locator: Mapped[str | None] = mapped_column(Text, default=None)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    first_observed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    sha256: Mapped[str] = mapped_column(Text)
    as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
