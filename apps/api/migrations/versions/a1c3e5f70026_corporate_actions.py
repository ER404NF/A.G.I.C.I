"""corporate actions

Revision ID: a1c3e5f70026
Revises: a1c3e5f70025
Create Date: 2026-11-06 10:12:44.118203

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "a1c3e5f70026"
down_revision: str | None = "a1c3e5f70025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTION_TYPES = (
    "CAPITAL_GAINS_DISTRIBUTION",
    "CASH_DIVIDEND",
    "CASH_MERGER",
    "FORWARD_SPLIT",
    "NAME_CHANGE",
    "PARTIAL_CALL",
    "REDEMPTION",
    "REORGANIZATION",
    "REVERSE_SPLIT",
    "RIGHTS_DISTRIBUTION",
    "SPIN_OFF",
    "STOCK_AND_CASH_MERGER",
    "STOCK_DIVIDEND",
    "STOCK_MERGER",
    "UNIT_SPLIT",
    "WORTHLESS_REMOVAL",
)


def upgrade() -> None:
    # M4.41 (CLOSEOUT 04-06, ADR-0085): corporate actions with their four separate times
    values = ", ".join(f"'{t}'" for t in ACTION_TYPES)
    op.create_table(
        "corporate_actions",
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("provider_action_id", sa.Text(), nullable=False),
        sa.Column("instrument_id", sa.Uuid(), nullable=True),
        sa.Column("action_type", sa.Text(), nullable=False),
        sa.Column("symbol", sa.Text(), nullable=False),
        sa.Column("cusip", sa.Text(), nullable=True),
        sa.Column("ex_date", sa.Date(), nullable=True),
        sa.Column("effective_date", sa.Date(), nullable=True),
        sa.Column("process_date", sa.Date(), nullable=False),
        sa.Column("record_date", sa.Date(), nullable=True),
        sa.Column("payable_date", sa.Date(), nullable=True),
        sa.Column("rate", sa.Numeric(), nullable=True),
        sa.Column("old_rate", sa.Numeric(), nullable=True),
        sa.Column("new_rate", sa.Numeric(), nullable=True),
        sa.Column("cash_rate", sa.Numeric(), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("provider_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            f"action_type IN ({values})", name=op.f("ck_corporate_actions_type_valid")
        ),
        sa.CheckConstraint("revision >= 1", name=op.f("ck_corporate_actions_revision_positive")),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.instrument_id"],
            name=op.f("fk_corporate_actions_instrument_id_instruments"),
        ),
        sa.PrimaryKeyConstraint(
            "provider_id", "provider_action_id", name=op.f("pk_corporate_actions")
        ),
    )
    op.create_index(
        "ix_corporate_actions_instrument_effective",
        "corporate_actions",
        ["instrument_id", "effective_date"],
        unique=False,
    )
    op.create_index("ix_corporate_actions_symbol", "corporate_actions", ["symbol"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_corporate_actions_symbol", table_name="corporate_actions")
    op.drop_index("ix_corporate_actions_instrument_effective", table_name="corporate_actions")
    op.drop_table("corporate_actions")
