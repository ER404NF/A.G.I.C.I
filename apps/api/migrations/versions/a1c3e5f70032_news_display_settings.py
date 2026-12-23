"""news display settings (the storage setting)

Revision ID: a1c3e5f70032
Revises: a1c3e5f70031
Create Date: 2026-12-20 15:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1c3e5f70032"
down_revision: str | None = "a1c3e5f70031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "news_display_settings",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("shrink_after_days", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "shrink_after_days IS NULL OR shrink_after_days BETWEEN 1 AND 365",
            name=op.f("ck_news_display_settings_shrink_days_range"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_news_display_settings_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_news_display_settings")),
    )


def downgrade() -> None:
    op.drop_table("news_display_settings")
