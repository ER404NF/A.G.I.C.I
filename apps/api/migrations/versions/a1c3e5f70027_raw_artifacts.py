"""raw provider artifacts

Revision ID: a1c3e5f70027
Revises: a1c3e5f70026
Create Date: 2026-11-06 14:03:11.552210

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "a1c3e5f70027"
down_revision: str | None = "a1c3e5f70026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # M4.54 / M4.62 (CLOSEOUT 04-08, ADR-0086): the manifest of raw provider answers
    op.create_table(
        "market_data_raw_artifacts",
        sa.Column("artifact_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("feed_id", sa.Text(), nullable=False),
        sa.Column("instrument_id", sa.Uuid(), nullable=True),
        sa.Column("timeframe_seconds", sa.Integer(), nullable=True),
        sa.Column("window_start_ns", sa.BigInteger(), nullable=True),
        sa.Column("window_end_ns", sa.BigInteger(), nullable=True),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("raw_bytes", sa.BigInteger(), nullable=False),
        sa.Column("stored_bytes", sa.BigInteger(), nullable=False),
        sa.Column(
            "request",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("pruned_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "kind IN ('REST_BARS')", name=op.f("ck_market_data_raw_artifacts_kind_valid")
        ),
        sa.CheckConstraint(
            "window_start_ns IS NULL OR window_start_ns < window_end_ns",
            name=op.f("ck_market_data_raw_artifacts_window"),
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.instrument_id"],
            name=op.f("fk_market_data_raw_artifacts_instrument_id_instruments"),
        ),
        sa.PrimaryKeyConstraint("artifact_id", name=op.f("pk_market_data_raw_artifacts")),
    )
    op.create_index(
        "uq_market_data_raw_artifacts_path",
        "market_data_raw_artifacts",
        ["relative_path"],
        unique=True,
    )
    op.create_index(
        "ix_market_data_raw_artifacts_live",
        "market_data_raw_artifacts",
        ["pruned_at", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_market_data_raw_artifacts_live", table_name="market_data_raw_artifacts")
    op.drop_index("uq_market_data_raw_artifacts_path", table_name="market_data_raw_artifacts")
    op.drop_table("market_data_raw_artifacts")
