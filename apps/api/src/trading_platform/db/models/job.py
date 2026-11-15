"""``jobs`` table (M1.7.5) — storage for the PostgreSQL-backed job queue
(the queue itself, M1.12+, isn't built yet; this is only the table).

Source: spec/milestones/M01.md, M1.7.5 (`jobs`).

The spec's ``UNIQUE(job_type, idempotency_key) WHERE idempotency_key
IS NOT NULL`` is written as literal partial-index DDL, not a plain
unique constraint — so it's modeled here as a partial unique
``Index``, matching that exact syntax, rather than relying on the fact
that a plain ``UniqueConstraint`` over a nullable column would already
behave equivalently under standard SQL NULL semantics.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, Text, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.naming import conv

from trading_platform.db.base import Base

JOB_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        # `conv(...)` marks the name as already-final — without it,
        # SQLAlchemy's naming convention (db/base.py's
        # `NAMING_CONVENTION`) treats a plain string `name=` on
        # `CheckConstraint` as the raw "%(constraint_name)s" token
        # input and re-templates it into
        # "ck_jobs_ck_jobs_status_valid" (doubled) — found by actually
        # inspecting the compiled table via `Base.metadata`, not
        # assumed from reading this line alone.
        CheckConstraint(f"status IN {JOB_STATUSES!r}", name=conv("ck_jobs_status_valid")),
        Index(
            "uq_jobs_job_type_idempotency_key",
            "job_type",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_jobs_status_available_at_priority", "status", "available_at", "priority"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="queued")
    priority: Mapped[int] = mapped_column(default=100)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    result: Mapped[dict | None] = mapped_column(JSONB, default=None)
    error_code: Mapped[str | None] = mapped_column(Text, default=None)
    error_message: Mapped[str | None] = mapped_column(Text, default=None)
    attempt_count: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=3)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(Text, default=None)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    idempotency_key: Mapped[str | None] = mapped_column(Text, default=None)
