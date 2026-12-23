"""wallet tabs: sort order and archive

Revision ID: a1c3e5f70030
Revises: a1c3e5f70029
Create Date: 2026-12-20 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1c3e5f70030"
down_revision: str | None = "a1c3e5f70029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "paper_wallets",
        sa.Column("sort_order", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.add_column(
        "paper_wallets", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True)
    )
    # Keep today's tab order: number the existing wallets by creation time, per owner.
    op.execute(
        "UPDATE paper_wallets w SET sort_order = r.n FROM ("
        "SELECT wallet_id, row_number() OVER (PARTITION BY user_id "
        "ORDER BY created_at, wallet_id) AS n FROM paper_wallets) r "
        "WHERE w.wallet_id = r.wallet_id"
    )


def downgrade() -> None:
    op.drop_column("paper_wallets", "archived_at")
    op.drop_column("paper_wallets", "sort_order")
