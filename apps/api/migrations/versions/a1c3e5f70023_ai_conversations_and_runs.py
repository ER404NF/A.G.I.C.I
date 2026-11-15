"""ai conversations and runs

Revision ID: a1c3e5f70023
Revises: a1c3e5f70022
Create Date: 2026-10-20 06:38:53.441818

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "a1c3e5f70023"
down_revision: str | None = "a1c3e5f70022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_conversations",
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("instrument_id", sa.Uuid(), nullable=True),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(scope = 'GLOBAL' AND instrument_id IS NULL AND as_of IS NULL) OR (scope = 'INSTRUMENT_BOUND' AND instrument_id IS NOT NULL AND as_of IS NULL) OR (scope = 'REPLAY_BOUND' AND as_of IS NOT NULL)",
            name=op.f("ck_ai_conversations_scope_matches_binding"),
        ),
        sa.CheckConstraint("btrim(title) <> ''", name=op.f("ck_ai_conversations_has_title")),
        sa.CheckConstraint(
            "scope IN ('GLOBAL', 'INSTRUMENT_BOUND', 'REPLAY_BOUND')",
            name=op.f("ck_ai_conversations_scope_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.instrument_id"],
            name=op.f("fk_ai_conversations_instrument_id_instruments"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_ai_conversations_user_id_users")
        ),
        sa.PrimaryKeyConstraint("conversation_id", name=op.f("pk_ai_conversations")),
        sa.UniqueConstraint(
            "conversation_id", "user_id", name="uq_ai_conversations_conversation_user"
        ),
    )
    op.create_index(
        "ix_ai_conversations_user_recent",
        "ai_conversations",
        ["user_id", "updated_at"],
        unique=False,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_table(
        "ai_runs",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Text(), nullable=False),
        sa.Column("tool_registry_version", sa.Text(), nullable=False),
        sa.Column("tool_registry_fingerprint", sa.Text(), nullable=False),
        sa.Column("retrieval_version", sa.Text(), nullable=True),
        sa.Column("context_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("rounds", sa.Integer(), nullable=False),
        sa.Column("tools_offered", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("regenerations", sa.Integer(), nullable=False),
        sa.Column(
            "insufficient_evidence", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("history_dropped", sa.Integer(), nullable=False),
        sa.Column("results_omitted", sa.Integer(), nullable=False),
        sa.Column("input_token_count", sa.Integer(), nullable=True),
        sa.Column("output_token_count", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "status IN ('COMPLETED', 'FAILED', 'CANCELLED')", name=op.f("ck_ai_runs_status_valid")
        ),
        sa.CheckConstraint("rounds >= 0", name=op.f("ck_ai_runs_rounds_not_negative")),
        sa.ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["ai_conversations.conversation_id", "ai_conversations.user_id"],
            name="fk_ai_runs_conversation_user",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_ai_runs_user_id_users")),
        sa.PrimaryKeyConstraint("run_id", name=op.f("pk_ai_runs")),
        sa.UniqueConstraint("run_id", "user_id", name="uq_ai_runs_run_user"),
    )
    op.create_index("ix_ai_runs_conversation", "ai_runs", ["conversation_id"], unique=False)
    op.create_index("ix_ai_runs_user_started", "ai_runs", ["user_id", "started_at"], unique=False)
    op.create_table(
        "ai_evidence",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("evidence_id", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("provider_call_id", sa.Text(), nullable=False),
        sa.Column("tool_name", sa.Text(), nullable=False),
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("source_object_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("publisher", sa.Text(), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("locator", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("position >= 1", name=op.f("ck_ai_evidence_position_positive")),
        sa.ForeignKeyConstraint(
            ["run_id"], ["ai_runs.run_id"], name=op.f("fk_ai_evidence_run_id_ai_runs")
        ),
        sa.PrimaryKeyConstraint("run_id", "evidence_id", name=op.f("pk_ai_evidence")),
        sa.UniqueConstraint("run_id", "position", name="uq_ai_evidence_run_position"),
    )
    op.create_table(
        "ai_messages",
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("citations", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("model_run_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("btrim(content) <> ''", name=op.f("ck_ai_messages_has_content")),
        sa.CheckConstraint(
            "role = 'assistant' OR citations IS NULL",
            name=op.f("ck_ai_messages_citations_only_on_answers"),
        ),
        sa.CheckConstraint("role IN ('user', 'assistant')", name=op.f("ck_ai_messages_role_valid")),
        sa.CheckConstraint("seq >= 1", name=op.f("ck_ai_messages_seq_positive")),
        sa.ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["ai_conversations.conversation_id", "ai_conversations.user_id"],
            name="fk_ai_messages_conversation_user",
        ),
        sa.ForeignKeyConstraint(
            ["model_run_id", "user_id"],
            ["ai_runs.run_id", "ai_runs.user_id"],
            name="fk_ai_messages_run_user",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_ai_messages_user_id_users")
        ),
        sa.PrimaryKeyConstraint("message_id", name=op.f("pk_ai_messages")),
        sa.UniqueConstraint("conversation_id", "seq", name="uq_ai_messages_conversation_seq"),
    )
    op.create_index(
        "ix_ai_messages_user_conversation",
        "ai_messages",
        ["user_id", "conversation_id"],
        unique=False,
    )
    op.create_table(
        "ai_tool_calls",
        sa.Column("tool_call_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("provider_call_id", sa.Text(), nullable=False),
        sa.Column("tool_name", sa.Text(), nullable=False),
        sa.Column("tool_version", sa.Text(), nullable=True),
        sa.Column("arguments_hash", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("result_bytes", sa.Integer(), nullable=False),
        sa.Column("result_hash", sa.Text(), nullable=True),
        sa.Column("evidence_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint("seq >= 1", name=op.f("ck_ai_tool_calls_seq_positive")),
        sa.ForeignKeyConstraint(
            ["run_id"], ["ai_runs.run_id"], name=op.f("fk_ai_tool_calls_run_id_ai_runs")
        ),
        sa.PrimaryKeyConstraint("tool_call_id", name=op.f("pk_ai_tool_calls")),
        sa.UniqueConstraint("run_id", "seq", name="uq_ai_tool_calls_run_seq"),
    )
    op.create_index("ix_ai_tool_calls_run", "ai_tool_calls", ["run_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_ai_tool_calls_run", table_name="ai_tool_calls")
    op.drop_table("ai_tool_calls")
    op.drop_index("ix_ai_messages_user_conversation", table_name="ai_messages")
    op.drop_table("ai_messages")
    op.drop_table("ai_evidence")
    op.drop_index("ix_ai_runs_user_started", table_name="ai_runs")
    op.drop_index("ix_ai_runs_conversation", table_name="ai_runs")
    op.drop_table("ai_runs")
    op.drop_index(
        "ix_ai_conversations_user_recent",
        table_name="ai_conversations",
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.drop_table("ai_conversations")
