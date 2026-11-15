"""The ``chart_drawings`` table (M7.80).

``owner_user_id`` references ``users.id`` (the spec's ``users(user_id)``). ``layout_id`` refers to a
chart layout but is deliberately NOT a foreign key: an archived layout must not cascade into the
user's drawings, and ownership of the reference is checked by the service on every write instead.
``deleted_at`` gives a server-side recovery and audit window (M7.85).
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
    ForeignKey,
    Index,
    Integer,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from trading_platform.db.base import Base
from trading_platform.drawings.enums import DrawingScope, DrawingType

_NOW = func.now()


def _in(column: str, enum: type[DrawingScope] | type[DrawingType]) -> str:
    return f"{column} IN ({', '.join(repr(member.value) for member in enum)})"


class ChartDrawing(Base):
    __tablename__ = "chart_drawings"
    __table_args__ = (
        CheckConstraint(_in("drawing_type", DrawingType), name="ck_chart_drawings_type_valid"),
        CheckConstraint(_in("scope", DrawingScope), name="ck_chart_drawings_scope_valid"),
        CheckConstraint("version >= 1", name="ck_chart_drawings_version_positive"),
        Index(
            "ix_chart_drawings_owner_instrument",
            "owner_user_id",
            "instrument_id",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    drawing_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("instruments.instrument_id"))
    layout_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    chart_slot_id: Mapped[str | None] = mapped_column(Text, default=None)
    drawing_type: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(Text)
    pane_role: Mapped[str] = mapped_column(Text)
    anchors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    geometry_options: Mapped[dict[str, Any]] = mapped_column(JSONB)
    style: Mapped[dict[str, Any]] = mapped_column(JSONB)
    visibility: Mapped[dict[str, Any]] = mapped_column(JSONB)
    price_basis: Mapped[str] = mapped_column(Text)
    locked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    z_index: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    version: Mapped[int] = mapped_column(BigInteger, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
