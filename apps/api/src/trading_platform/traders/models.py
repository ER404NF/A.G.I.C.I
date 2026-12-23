"""AI trader tables. A trader is bound to one demo wallet; retiring keeps every row."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from trading_platform.db.base import Base

_NOW = func.now()


class AiTraderRow(Base):
    __tablename__ = "ai_traders"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE', 'PAUSED', 'RETIRED')", name="ck_ai_traders_status"),
        # one live trader per wallet; a retired one frees it
        Index(
            "uq_ai_traders_live_wallet",
            "wallet_id",
            unique=True,
            postgresql_where=text("status <> 'RETIRED'"),
        ),
        Index("ix_ai_traders_user", "user_id"),
    )

    trader_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    wallet_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("paper_wallets.wallet_id", ondelete="RESTRICT")
    )
    name: Mapped[str] = mapped_column(Text)
    model_tag: Mapped[str] = mapped_column(Text)
    #: the trader's standing instructions: what it has learned and how it should trade
    playbook: Mapped[str] = mapped_column(Text, default="", server_default="")
    status: Mapped[str] = mapped_column(Text, default="ACTIVE", server_default="ACTIVE")
    sort_order: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class AiTraderRetirementRow(Base):
    """What was true when the trader was retired, and what the owner wrote down about it."""

    __tablename__ = "ai_trader_retirements"

    trader_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("ai_traders.trader_id", ondelete="CASCADE"), primary_key=True
    )
    history: Mapped[dict[str, object]] = mapped_column(JSONB)
    lessons: Mapped[str] = mapped_column(Text)
    playbook_before: Mapped[str] = mapped_column(Text)
    playbook_after: Mapped[str] = mapped_column(Text)
    retired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
