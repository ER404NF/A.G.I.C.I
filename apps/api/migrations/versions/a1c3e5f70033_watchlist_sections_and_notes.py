"""watchlist sections and market notes

Revision ID: a1c3e5f70033
Revises: a1c3e5f70032
Create Date: 2026-12-20 16:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1c3e5f70033"
down_revision: str | None = "a1c3e5f70032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "watchlist_sections",
        sa.Column("section_id", sa.Uuid(), nullable=False),
        sa.Column("watchlist_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("normalized_name", sa.String(length=60), nullable=False),
        sa.Column("sort_order", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["watchlist_id"],
            ["watchlists.watchlist_id"],
            name=op.f("fk_watchlist_sections_watchlist_id_watchlists"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("section_id", name=op.f("pk_watchlist_sections")),
    )
    op.create_index(
        "uq_watchlist_sections_name",
        "watchlist_sections",
        ["watchlist_id", "normalized_name"],
        unique=True,
    )
    op.add_column("watchlist_items", sa.Column("section_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_watchlist_items_section_id_watchlist_sections"),
        "watchlist_items",
        "watchlist_sections",
        ["section_id"],
        ["section_id"],
        ondelete="SET NULL",
    )
    op.create_table(
        "market_notes",
        sa.Column("note_id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=16), server_default="OWNER", nullable=False),
        sa.Column("instrument_id", sa.Uuid(), nullable=True),
        sa.Column("news_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "source IN ('OWNER', 'NEWS_AGENT')", name=op.f("ck_market_notes_source_valid")
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name=op.f("fk_market_notes_owner_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.instrument_id"],
            name=op.f("fk_market_notes_instrument_id_instruments"),
        ),
        sa.ForeignKeyConstraint(
            ["news_id"], ["news_items.news_id"], name=op.f("fk_market_notes_news_id_news_items")
        ),
        sa.PrimaryKeyConstraint("note_id", name=op.f("pk_market_notes")),
    )
    op.create_index("ix_market_notes_user_created", "market_notes", ["owner_user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_market_notes_user_created", table_name="market_notes")
    op.drop_table("market_notes")
    op.drop_constraint(
        op.f("fk_watchlist_items_section_id_watchlist_sections"),
        "watchlist_items",
        type_="foreignkey",
    )
    op.drop_column("watchlist_items", "section_id")
    op.drop_index("uq_watchlist_sections_name", table_name="watchlist_sections")
    op.drop_table("watchlist_sections")
