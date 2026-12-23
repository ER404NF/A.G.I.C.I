"""ai traders and their retirement record

Revision ID: a1c3e5f70031
Revises: a1c3e5f70030
Create Date: 2026-12-20 14:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a1c3e5f70031"
down_revision: str | None = "a1c3e5f70030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_traders",
        sa.Column("trader_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("wallet_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("model_tag", sa.Text(), nullable=False),
        sa.Column("playbook", sa.Text(), server_default="", nullable=False),
        sa.Column("status", sa.Text(), server_default="ACTIVE", nullable=False),
        sa.Column("sort_order", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'PAUSED', 'RETIRED')",
            name=op.f("ck_ai_traders_ck_ai_traders_status"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_ai_traders_user_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["wallet_id"],
            ["paper_wallets.wallet_id"],
            name=op.f("fk_ai_traders_wallet_id_paper_wallets"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("trader_id", name=op.f("pk_ai_traders")),
    )
    op.create_index("ix_ai_traders_user", "ai_traders", ["user_id"], unique=False)
    op.create_index(
        "uq_ai_traders_live_wallet",
        "ai_traders",
        ["wallet_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'RETIRED'"),
    )
    op.create_table(
        "ai_trader_retirements",
        sa.Column("trader_id", sa.Uuid(), nullable=False),
        sa.Column("history", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("lessons", sa.Text(), nullable=False),
        sa.Column("playbook_before", sa.Text(), nullable=False),
        sa.Column("playbook_after", sa.Text(), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["trader_id"],
            ["ai_traders.trader_id"],
            name=op.f("fk_ai_trader_retirements_trader_id_ai_traders"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("trader_id", name=op.f("pk_ai_trader_retirements")),
    )


def downgrade() -> None:
    op.drop_table("ai_trader_retirements")
    op.drop_index("uq_ai_traders_live_wallet", table_name="ai_traders")
    op.drop_index("ix_ai_traders_user", table_name="ai_traders")
    op.drop_table("ai_traders")
