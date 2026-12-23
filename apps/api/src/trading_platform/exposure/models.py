"""Exposure tables (ADR-0105).

Two kinds of data that never mix. Public records (snapshots, events, footprints) carry when the
source published them and when this app first had them, and are only ever added to. The user's own
rows (holdings, matches) are ended, never deleted, so an earlier view can still be explained.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from trading_platform.db.base import Base

_Instant = DateTime(timezone=True)


class ExposureSettingsRow(Base):
    """Off until the user turns it on. While off, no exposure source is contacted."""

    __tablename__ = "exposure_settings"

    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    changed_at: Mapped[datetime] = mapped_column(_Instant)


class SourceCheckRow(Base):
    """When each source was last asked and what came of it."""

    __tablename__ = "exposure_source_checks"

    source_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    last_attempt_at: Mapped[datetime] = mapped_column(_Instant)
    last_success_at: Mapped[datetime | None] = mapped_column(_Instant)
    last_error: Mapped[str | None] = mapped_column(Text)
    #: what the last good answer said, e.g. how many alerts had no polygon
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class FacilitySnapshotRow(Base):
    """One reporting year as EPA gave it on one day. A later change by EPA is a new snapshot."""

    __tablename__ = "exposure_facility_snapshots"
    __table_args__ = (
        Index("ix_exposure_facility_snapshots_year", "reporting_year", "observed_at"),
    )

    snapshot_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_id: Mapped[str] = mapped_column(String(40))
    reporting_year: Mapped[int] = mapped_column(Integer)
    source_url: Mapped[str] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(String(64))  # of the file as received
    records_sha256: Mapped[str] = mapped_column(String(64))  # of the rows, whatever their order
    parser_version: Mapped[str] = mapped_column(String(40))
    row_count: Mapped[int] = mapped_column(Integer)
    observed_at: Mapped[datetime] = mapped_column(_Instant)


class FacilityRow(Base):
    __tablename__ = "exposure_facilities"

    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("exposure_facility_snapshots.snapshot_id", ondelete="CASCADE"),
        primary_key=True,
    )
    facility_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    naics_code: Mapped[str | None] = mapped_column(String(12))
    parent_text: Mapped[str | None] = mapped_column(Text)
    owner_note: Mapped[str | None] = mapped_column(String(24))


class FacilityOwnerRow(Base):
    __tablename__ = "exposure_facility_owners"
    __table_args__ = (
        ForeignKeyConstraint(
            ["snapshot_id", "facility_id"],
            ["exposure_facilities.snapshot_id", "exposure_facilities.facility_id"],
            name="fk_exposure_facility_owners_facility",
            ondelete="CASCADE",
        ),
        Index("ix_exposure_facility_owners_name", "normalized_name"),
    )

    snapshot_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    facility_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    position: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(Text)
    normalized_name: Mapped[str] = mapped_column(Text)
    share: Mapped[Decimal | None] = mapped_column(Numeric(7, 4))


class ExposureEventRow(Base):
    __tablename__ = "exposure_events"
    __table_args__ = (
        UniqueConstraint("source_id", "source_event_id"),
        CheckConstraint("kind IN ('EARTHQUAKE', 'WEATHER_ALERT', 'STORM')", name="kind_valid"),
        Index("ix_exposure_events_started", "started_at"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(16))
    source_id: Mapped[str] = mapped_column(String(40))
    source_event_id: Mapped[str] = mapped_column(String(200))
    started_at: Mapped[datetime] = mapped_column(_Instant)
    first_observed_at: Mapped[datetime] = mapped_column(_Instant)


class EventVersionRow(Base):
    """What a source said about an event at one time. A changed answer is a new row."""

    __tablename__ = "exposure_event_versions"
    __table_args__ = (
        Index("ix_exposure_event_versions_event", "event_id", "observed_at"),
        Index("ix_exposure_event_versions_message", "source_message_id"),
    )

    version_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("exposure_events.event_id", ondelete="CASCADE")
    )
    #: the alert's own number: a later alert names it to say what it replaces
    source_message_id: Mapped[str | None] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(Text)
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    ends_at: Mapped[datetime | None] = mapped_column(_Instant)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    content_sha256: Mapped[str] = mapped_column(String(64))
    source_updated_at: Mapped[datetime] = mapped_column(_Instant)
    observed_at: Mapped[datetime] = mapped_column(_Instant)


class FootprintRow(Base):
    """Where an event was felt, as one source product said at one time."""

    __tablename__ = "exposure_footprints"
    __table_args__ = (
        UniqueConstraint("event_id", "product_id", "source_updated_at"),
        CheckConstraint(
            "kind IN ('SHAKEMAP', 'ALERT_AREA', 'WIND_EXTENT')",
            name="kind_valid",
        ),
        CheckConstraint(
            "(skipped_reason IS NOT NULL) OR (grid IS NOT NULL) OR (areas IS NOT NULL)",
            name="has_shape_or_reason",
        ),
    )

    footprint_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("exposure_events.event_id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(16))
    product_id: Mapped[str] = mapped_column(String(200))
    product_version: Mapped[str | None] = mapped_column(String(40))
    review_status: Mapped[str | None] = mapped_column(String(40))
    #: the source's own order of preference between products; higher is preferred
    weight: Mapped[int] = mapped_column(Integer, default=0)
    source_updated_at: Mapped[datetime] = mapped_column(_Instant)
    observed_at: Mapped[datetime] = mapped_column(_Instant)
    source_url: Mapped[str | None] = mapped_column(Text)
    content_sha256: Mapped[str | None] = mapped_column(String(64))
    parser_version: Mapped[str] = mapped_column(String(40))
    #: set when the shape was not stored; the page shows it
    skipped_reason: Mapped[str | None] = mapped_column(Text)
    grid_spec: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    grid: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    areas: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True), deferred=True
    )


class ExposureHoldingRow(Base):
    __tablename__ = "exposure_holdings"
    __table_args__ = (
        Index(
            "uq_exposure_holdings_active_name",
            "owner_user_id",
            "normalized_name",
            unique=True,
            postgresql_where=text("removed_at IS NULL"),
        ),
        CheckConstraint("weight IS NULL OR (weight >= 0 AND weight <= 100)", name="weight_valid"),
    )

    holding_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(200))
    normalized_name: Mapped[str] = mapped_column(String(200))
    ticker: Mapped[str | None] = mapped_column(String(20))
    weight: Mapped[Decimal | None] = mapped_column(Numeric(9, 4))  # percent, as the user wrote it
    added_at: Mapped[datetime] = mapped_column(_Instant)
    removed_at: Mapped[datetime | None] = mapped_column(_Instant)


class OwnerMatchRow(Base):
    """The user's own decision about one owner name in EPA's records and one holding."""

    __tablename__ = "exposure_owner_matches"
    __table_args__ = (
        Index(
            "uq_exposure_owner_matches_active",
            "holding_id",
            "normalized_owner_name",
            unique=True,
            postgresql_where=text("undone_at IS NULL"),
        ),
        CheckConstraint("decision IN ('MATCH', 'NOT_MATCH')", name="decision_valid"),
        CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to", name="dates_valid"
        ),
    )

    match_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    holding_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("exposure_holdings.holding_id", ondelete="CASCADE")
    )
    owner_name: Mapped[str] = mapped_column(Text)
    normalized_owner_name: Mapped[str] = mapped_column(Text)
    decision: Mapped[str] = mapped_column(String(12))
    basis: Mapped[str] = mapped_column(Text)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    confirmed_at: Mapped[datetime] = mapped_column(_Instant)
    undone_at: Mapped[datetime | None] = mapped_column(_Instant)
