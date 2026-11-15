"""``users`` table (M1.7.5).

Source: spec/milestones/M01.md, M1.7.5 (`users`). Open registration is
disabled in M1 — owner creation is CLI-only (M1.8.3, ``cli.py``'s
``create-owner``; enforced at the CLI/service layer, not by this table).

The spec's field list names the column ``email`` with the note
"CITEXT-like normalized text or lowercased unique text", while its
constraint list separately says ``UNIQUE(normalized_email)``. Rather
than invent a second column the field list never mentions, this reads
the single ``email`` column as *always holding the normalized
(lowercased) value* — the constraint's "normalized_email" is a
description of that column's content, not a second column. Normalizing
on write is the caller's job (there is no service layer yet);
this table only enforces the uniqueness.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from trading_platform.db.base import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(Text, unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(default=True)
    is_owner: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
