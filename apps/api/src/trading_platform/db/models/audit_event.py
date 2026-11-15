"""``audit_events`` table (M1.7.5).

Source: spec/milestones/M01.md, M1.7.5 (`audit_events`). No secrets or
raw broker payloads belong in ``metadata`` — that rule is enforced by
convention/review at write time, not something a column type can
express. ``actor_user_id`` deliberately has **no** foreign key: an
audit trail must remain readable even if the referenced user record is
later altered or removed, and the spec's own field list doesn't attach
a foreign key here (unlike ``auth_sessions.user_id``, which explicitly
is ``FK users(id)``).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Text, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from trading_platform.db.base import Base


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    request_id: Mapped[str | None] = mapped_column(Text, default=None)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    actor_type: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    operation: Mapped[str] = mapped_column(Text)
    resource_type: Mapped[str | None] = mapped_column(Text, default=None)
    resource_id: Mapped[str | None] = mapped_column(Text, default=None)
    outcome: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text)
    ip_hash: Mapped[str | None] = mapped_column(Text, default=None)
    # `metadata` is reserved on Declarative models (Base.metadata is the
    # schema catalog) — mapped to a differently-named Python attribute,
    # same DB column name.
    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, default=dict, server_default="{}")
