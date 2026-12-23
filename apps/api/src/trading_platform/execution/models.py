"""The demo-trading tables (ADR-0101). PAPER only: there is deliberately no environment column a
later change could flip to live; a live path needs its own tables and its own decision (M15.4)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from trading_platform.db.base import Base

_NOW = func.now()


class PaperWalletRow(Base):
    __tablename__ = "paper_wallets"
    __table_args__ = (
        CheckConstraint("initial_balance > 0", name="ck_paper_wallets_balance_positive"),
        CheckConstraint(
            "leverage IS NULL OR leverage BETWEEN 1 AND 500", name="ck_paper_wallets_leverage"
        ),
        Index("ix_paper_wallets_user", "user_id"),
    )

    wallet_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(Text, default="USD", server_default="USD")
    initial_balance: Mapped[Decimal] = mapped_column(Numeric)
    balance: Mapped[Decimal] = mapped_column(Numeric)
    leverage: Mapped[int | None] = mapped_column(Integer, default=None)
    max_order_value: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    max_daily_loss: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    halted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    day: Mapped[date | None] = mapped_column(Date, default=None)
    day_start_equity: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    #: the order of the wallet tabs; archiving hides a wallet and deletes nothing
    sort_order: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class PaperOrderRow(Base):
    __tablename__ = "paper_orders"
    __table_args__ = (
        UniqueConstraint("wallet_id", "client_order_id", name="uq_paper_orders_client_id"),
        CheckConstraint("side IN ('BUY', 'SELL')", name="ck_paper_orders_side"),
        CheckConstraint(
            "status IN ('WORKING', 'FILLED', 'CANCELED', 'REJECTED')",
            name="ck_paper_orders_status",
        ),
        Index("ix_paper_orders_status", "status"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    wallet_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("paper_wallets.wallet_id", ondelete="CASCADE")
    )
    client_order_id: Mapped[str] = mapped_column(Text)
    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("instruments.instrument_id"))
    side: Mapped[str] = mapped_column(Text)
    order_type: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal] = mapped_column(Numeric)
    limit_price: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    stop_price: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    stop_loss: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    take_profit: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    reduce_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    #: the two exits of one entry share it: filling one cancels the other
    exit_group: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    stop_hit: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    status: Mapped[str] = mapped_column(Text)
    reject_reason: Mapped[str | None] = mapped_column(Text, default=None)
    reject_detail: Mapped[str | None] = mapped_column(Text, default=None)
    fill_price: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PaperOrderEventRow(Base):
    """Append-only: the order's history (M15.7). The order row is its projection."""

    __tablename__ = "paper_order_events"
    __table_args__ = (Index("ix_paper_order_events_order", "order_id", "at"),)

    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("paper_orders.order_id", ondelete="CASCADE")
    )
    event_type: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    price: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    detail: Mapped[str | None] = mapped_column(Text, default=None)


class PaperFillRow(Base):
    __tablename__ = "paper_fills"
    __table_args__ = (
        UniqueConstraint("order_id", name="uq_paper_fills_order"),  # no partial fills here
        Index("ix_paper_fills_wallet", "wallet_id", "executed_at"),
    )

    fill_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("paper_orders.order_id", ondelete="CASCADE")
    )
    wallet_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("paper_wallets.wallet_id", ondelete="CASCADE")
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("instruments.instrument_id"))
    side: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal] = mapped_column(Numeric)
    price: Mapped[Decimal] = mapped_column(Numeric)
    realized: Mapped[Decimal] = mapped_column(Numeric)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PaperPositionRow(Base):
    """A projection of the fills: one net quantity per wallet and instrument."""

    __tablename__ = "paper_positions"

    wallet_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("paper_wallets.wallet_id", ondelete="CASCADE"), primary_key=True
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("instruments.instrument_id"), primary_key=True
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric)
    average_price: Mapped[Decimal] = mapped_column(Numeric)
