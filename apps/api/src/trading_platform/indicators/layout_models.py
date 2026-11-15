"""Chart indicator layout tables (M6.191-M6.194).

A layout is a named, owner-scoped set of indicator instances that follows the user across
instruments (Default Analysis: EMA20, EMA50, RSI14, MACD). ``parameters`` is the mathematics and is
validated by the registry; ``style`` is presentation only and never affects a calculation (M6.199).
``owner_user_id`` references ``users.id`` (the spec's ``users(user_id)``).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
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

_NOW = func.now()


class ChartIndicatorLayout(Base):
    __tablename__ = "chart_indicator_layouts"
    __table_args__ = (
        # at most one ACTIVE default layout per owner
        Index(
            "uq_chart_indicator_layouts_default",
            "owner_user_id",
            unique=True,
            postgresql_where=text("is_default AND archived_at IS NULL"),
        ),
        Index("ix_chart_indicator_layouts_owner", "owner_user_id"),
    )

    layout_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(Text)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    version: Mapped[int] = mapped_column(BigInteger, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class ChartIndicatorInstance(Base):
    __tablename__ = "chart_indicator_instances"
    __table_args__ = (Index("ix_chart_indicator_instances_layout", "layout_id", "pane_order"),)

    instance_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    layout_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("chart_indicator_layouts.layout_id", ondelete="CASCADE")
    )
    indicator_id: Mapped[str] = mapped_column(Text)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONB)
    style: Mapped[dict[str, Any]] = mapped_column(JSONB)
    pane_order: Mapped[int] = mapped_column(Integer)
    visible: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    collapsed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
