"""news revision status

Revision ID: a1c3e5f70014
Revises: a1c3e5f70013
Create Date: 2026-10-19 03:14:07.521137

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1c3e5f70014"
down_revision: str | None = "a1c3e5f70013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "news_revisions",
        sa.Column("status", sa.Text(), server_default="ACTIVE", nullable=False),
    )
    op.add_column(
        "news_revisions",
        sa.Column("basis", sa.Text(), server_default="PUBLISHER_FEED", nullable=False),
    )
    op.add_column("news_revisions", sa.Column("note", sa.Text(), nullable=True))
    # every revision that exists was written by the collector seeing a publisher change the text, so
    # the first is the item as first seen and each later one is an update
    op.execute("UPDATE news_revisions SET status = 'UPDATED' WHERE revision_number > 1")
    op.create_check_constraint(
        op.f("ck_news_revisions_revision_status"),
        "news_revisions",
        "status IN ('ACTIVE', 'UPDATED', 'CORRECTED', 'RETRACTED', 'DELETED_AT_SOURCE')",
    )
    op.create_check_constraint(
        op.f("ck_news_revisions_revision_basis"),
        "news_revisions",
        "basis IN ('PUBLISHER_FEED', 'OPERATOR')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_news_revisions_revision_basis"), "news_revisions", type_="check")
    op.drop_constraint(op.f("ck_news_revisions_revision_status"), "news_revisions", type_="check")
    op.drop_column("news_revisions", "note")
    op.drop_column("news_revisions", "basis")
    op.drop_column("news_revisions", "status")
