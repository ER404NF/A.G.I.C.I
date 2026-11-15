"""Watchlist tables (M3.12.1, M3.12.2).

``owner_user_id`` references ``users.id`` (the spec's ``users(user_id)``; the M1 users
table names its key ``id``). Items reference ``instruments.instrument_id`` — a UUID that
survives ticker changes and delistings, so a symbol change needs no watchlist migration
(M3.12.8). ``UNIQUE(watchlist_id, instrument_id)`` makes a duplicate within one list
impossible even under concurrent adds.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from trading_platform.db.base import Base

_NOW = func.now()


class Watchlist(Base):
    __tablename__ = "watchlists"
    __table_args__ = (
        # unique among ACTIVE lists only: archiving frees the name (M3.12.1)
        Index(
            "idx_watchlists_active_name",
            "owner_user_id",
            "normalized_name",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index("ix_watchlists_owner_user_id", "owner_user_id"),
    )

    watchlist_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(100))
    normalized_name: Mapped[str] = mapped_column(String(100))
    sort_order: Mapped[int] = mapped_column(BigInteger)
    version: Mapped[int] = mapped_column(BigInteger, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class WatchlistItem(Base):
    __tablename__ = "watchlist_items"
    __table_args__ = (
        UniqueConstraint(
            "watchlist_id", "instrument_id", name="uq_watchlist_items_list_instrument"
        ),
        Index("ix_watchlist_items_instrument_id", "instrument_id"),
    )

    watchlist_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    watchlist_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("watchlists.watchlist_id", ondelete="CASCADE")
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("instruments.instrument_id"))
    sort_order: Mapped[int] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(Text, default=None)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
