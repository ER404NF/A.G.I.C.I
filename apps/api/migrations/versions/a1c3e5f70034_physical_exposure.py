"""physical exposure: facilities, events, footprints, holdings, matches

Revision ID: a1c3e5f70034
Revises: a1c3e5f70033
Create Date: 2026-12-24 00:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a1c3e5f70034"
down_revision: str | None = "a1c3e5f70033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "exposure_events",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("source_id", sa.String(length=40), nullable=False),
        sa.Column("source_event_id", sa.String(length=200), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('EARTHQUAKE', 'WEATHER_ALERT', 'STORM')",
            name=op.f("ck_exposure_events_kind_valid"),
        ),
        sa.PrimaryKeyConstraint("event_id", name=op.f("pk_exposure_events")),
        sa.UniqueConstraint(
            "source_id", "source_event_id", name=op.f("uq_exposure_events_source_id")
        ),
    )
    op.create_index("ix_exposure_events_started", "exposure_events", ["started_at"])
    op.create_table(
        "exposure_facility_snapshots",
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.String(length=40), nullable=False),
        sa.Column("reporting_year", sa.Integer(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("records_sha256", sa.String(length=64), nullable=False),
        sa.Column("parser_version", sa.String(length=40), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("snapshot_id", name=op.f("pk_exposure_facility_snapshots")),
    )
    op.create_index(
        "ix_exposure_facility_snapshots_year",
        "exposure_facility_snapshots",
        ["reporting_year", "observed_at"],
    )
    op.create_table(
        "exposure_source_checks",
        sa.Column("source_id", sa.String(length=40), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("source_id", name=op.f("pk_exposure_source_checks")),
    )
    op.create_table(
        "exposure_event_versions",
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("source_message_id", sa.String(length=200), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["exposure_events.event_id"],
            name=op.f("fk_exposure_event_versions_event_id_exposure_events"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("version_id", name=op.f("pk_exposure_event_versions")),
    )
    op.create_index(
        "ix_exposure_event_versions_event", "exposure_event_versions", ["event_id", "observed_at"]
    )
    op.create_index(
        "ix_exposure_event_versions_message",
        "exposure_event_versions",
        ["source_message_id"],
    )
    op.create_table(
        "exposure_facilities",
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("facility_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("city", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("naics_code", sa.String(length=12), nullable=True),
        sa.Column("parent_text", sa.Text(), nullable=True),
        sa.Column("owner_note", sa.String(length=24), nullable=True),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["exposure_facility_snapshots.snapshot_id"],
            name=op.f("fk_exposure_facilities_snapshot_id_exposure_facility_snapshots"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("snapshot_id", "facility_id", name=op.f("pk_exposure_facilities")),
    )
    op.create_table(
        "exposure_footprints",
        sa.Column("footprint_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("product_id", sa.String(length=200), nullable=False),
        sa.Column("product_version", sa.String(length=40), nullable=True),
        sa.Column("review_status", sa.String(length=40), nullable=True),
        sa.Column("weight", sa.Integer(), nullable=False),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("content_sha256", sa.String(length=64), nullable=True),
        sa.Column("parser_version", sa.String(length=40), nullable=False),
        sa.Column("skipped_reason", sa.Text(), nullable=True),
        sa.Column("grid_spec", postgresql.JSONB(), nullable=True),
        sa.Column("grid", sa.LargeBinary(), nullable=True),
        sa.Column("areas", postgresql.JSONB(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('SHAKEMAP', 'ALERT_AREA', 'WIND_EXTENT')",
            name=op.f("ck_exposure_footprints_kind_valid"),
        ),
        sa.CheckConstraint(
            "(skipped_reason IS NOT NULL) OR (grid IS NOT NULL) OR (areas IS NOT NULL)",
            name=op.f("ck_exposure_footprints_has_shape_or_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["exposure_events.event_id"],
            name=op.f("fk_exposure_footprints_event_id_exposure_events"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("footprint_id", name=op.f("pk_exposure_footprints")),
        sa.UniqueConstraint(
            "event_id",
            "product_id",
            "source_updated_at",
            name=op.f("uq_exposure_footprints_event_id"),
        ),
    )
    op.create_table(
        "exposure_holdings",
        sa.Column("holding_id", sa.Uuid(), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("normalized_name", sa.String(length=200), nullable=False),
        sa.Column("ticker", sa.String(length=20), nullable=True),
        sa.Column("weight", sa.Numeric(precision=9, scale=4), nullable=True),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "weight IS NULL OR (weight >= 0 AND weight <= 100)",
            name=op.f("ck_exposure_holdings_weight_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name=op.f("fk_exposure_holdings_owner_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("holding_id", name=op.f("pk_exposure_holdings")),
    )
    op.create_index(
        "uq_exposure_holdings_active_name",
        "exposure_holdings",
        ["owner_user_id", "normalized_name"],
        unique=True,
        postgresql_where=sa.text("removed_at IS NULL"),
    )
    op.create_table(
        "exposure_settings",
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name=op.f("fk_exposure_settings_owner_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("owner_user_id", name=op.f("pk_exposure_settings")),
    )
    op.create_table(
        "exposure_facility_owners",
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("facility_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("normalized_name", sa.Text(), nullable=False),
        sa.Column("share", sa.Numeric(precision=7, scale=4), nullable=True),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "facility_id"],
            ["exposure_facilities.snapshot_id", "exposure_facilities.facility_id"],
            name="fk_exposure_facility_owners_facility",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "snapshot_id", "facility_id", "position", name=op.f("pk_exposure_facility_owners")
        ),
    )
    op.create_index(
        "ix_exposure_facility_owners_name",
        "exposure_facility_owners",
        ["normalized_name"],
    )
    op.create_table(
        "exposure_owner_matches",
        sa.Column("match_id", sa.Uuid(), nullable=False),
        sa.Column("holding_id", sa.Uuid(), nullable=False),
        sa.Column("owner_name", sa.Text(), nullable=False),
        sa.Column("normalized_owner_name", sa.Text(), nullable=False),
        sa.Column("decision", sa.String(length=12), nullable=False),
        sa.Column("basis", sa.Text(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "decision IN ('MATCH', 'NOT_MATCH')",
            name=op.f("ck_exposure_owner_matches_decision_valid"),
        ),
        sa.CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to",
            name=op.f("ck_exposure_owner_matches_dates_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["holding_id"],
            ["exposure_holdings.holding_id"],
            name=op.f("fk_exposure_owner_matches_holding_id_exposure_holdings"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("match_id", name=op.f("pk_exposure_owner_matches")),
    )
    op.create_index(
        "uq_exposure_owner_matches_active",
        "exposure_owner_matches",
        ["holding_id", "normalized_owner_name"],
        unique=True,
        postgresql_where=sa.text("undone_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("exposure_owner_matches")
    op.drop_table("exposure_facility_owners")
    op.drop_table("exposure_settings")
    op.drop_table("exposure_holdings")
    op.drop_table("exposure_footprints")
    op.drop_table("exposure_facilities")
    op.drop_table("exposure_event_versions")
    op.drop_table("exposure_source_checks")
    op.drop_table("exposure_facility_snapshots")
    op.drop_table("exposure_events")
