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
    CheckConstraint,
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


class WatchlistSection(Base):
    """A named group inside one watchlist ("Crypto", "Forex"). It only groups the display."""

    __tablename__ = "watchlist_sections"
    __table_args__ = (
        Index("uq_watchlist_sections_name", "watchlist_id", "normalized_name", unique=True),
    )

    section_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    watchlist_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("watchlists.watchlist_id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(60))
    normalized_name: Mapped[str] = mapped_column(String(60))
    sort_order: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class MarketNote(Base):
    """A short note shown beside the watchlist: written by the owner, or (later) by the news agent
    with the article it rests on. Dismissing hides it; nothing is deleted."""

    __tablename__ = "market_notes"
    __table_args__ = (
        CheckConstraint("source IN ('OWNER', 'NEWS_AGENT')", name="source_valid"),
        Index("ix_market_notes_user_created", "owner_user_id", "created_at"),
    )

    note_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE")
    )
    text: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16), default="OWNER", server_default="OWNER")
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("instruments.instrument_id"), default=None
    )
    news_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("news_items.news_id"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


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
    #: the section it is shown under; deleting the section only clears this (nothing is lost)
    section_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("watchlist_sections.section_id", ondelete="SET NULL"), default=None
    )
    note: Mapped[str | None] = mapped_column(Text, default=None)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
