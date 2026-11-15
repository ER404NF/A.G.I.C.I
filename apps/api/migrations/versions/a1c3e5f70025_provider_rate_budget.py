"""provider rate budget

Revision ID: a1c3e5f70025
Revises: a1c3e5f70024
Create Date: 2026-11-05 22:30:02.414111

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1c3e5f70025"
down_revision: str | None = "a1c3e5f70024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # M4.85 (CLOSEOUT 04-05, ADR-0083): the rate-limit budget every process shares
    op.create_table(
        "provider_rate_blocks",
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("blocked_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("provider_id", name=op.f("pk_provider_rate_blocks")),
    )
    op.create_table(
        "provider_rate_events",
        sa.Column("event_id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cost", sa.Integer(), nullable=False),
        sa.CheckConstraint("cost > 0", name=op.f("ck_provider_rate_events_cost_positive")),
        sa.PrimaryKeyConstraint("event_id", name=op.f("pk_provider_rate_events")),
    )
    op.create_index(
        "ix_provider_rate_events_provider_at",
        "provider_rate_events",
        ["provider_id", "at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_provider_rate_events_provider_at", table_name="provider_rate_events")
    op.drop_table("provider_rate_events")
    op.drop_table("provider_rate_blocks")
