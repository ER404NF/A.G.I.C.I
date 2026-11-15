"""ai runs reported models

Revision ID: a1c3e5f70024
Revises: a1c3e5f70023
Create Date: 2026-10-31 18:05:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "a1c3e5f70024"
down_revision: str | None = "a1c3e5f70023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # M10.57: the model names a provider reported answering a run (empty when it never said)
    op.add_column(
        "ai_runs",
        sa.Column(
            "reported_models",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("ai_runs", "reported_models")
