"""Instrument-master tables (M3.5).

Source: spec/milestones/M03.md, M3.5.1-M3.5.12.

Deliberate, documented deviations from the spec's literal DDL — each one is a
PostgreSQL constraint on the DDL as written, not a design change:

* ``issuer_instrument_links``: the spec's ``PRIMARY KEY (issuer_id,
  instrument_id, relationship_type, valid_from)`` includes a nullable
  ``valid_from``, and PostgreSQL forbids NULL in a primary key. A surrogate
  ``link_id`` is the key and the four-column natural key is a UNIQUE
  constraint with ``NULLS NOT DISTINCT`` (PostgreSQL 15+; the project pins 18),
  so "one open-ended link per triple" is still enforced.
* Every other spec UNIQUE that contains a nullable column
  (``instrument_identifiers``, ``provider_instruments``) uses the same
  ``NULLS NOT DISTINCT`` — a plain UNIQUE would let two rows with a NULL
  ``valid_from``/``provider_asset_id`` coexist, defeating the constraint.
* Enumerated text columns (type, lifecycle, alias type, ...) carry CHECK
  constraints generated from ``enums.py``.
* ``created_at``/``updated_at`` default to ``now()`` server-side.

Immutability: an instrument's UUID is its identity and is never reused or
rewritten; ``display_symbol`` is presentation metadata, never a key (M3.0).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.naming import conv

from trading_platform.db.base import Base
from trading_platform.instruments.enums import (
    AliasType,
    CandidateStatus,
    CandidateType,
    IdentifierType,
    IngestStatus,
    InstrumentType,
    IssuerIdentifierType,
    LifecycleStatus,
    RelationshipType,
    StatusEventType,
    values,
)


def _in(column: str, enum_class: type) -> str:
    """``column IN ('A', 'B', ...)``. Built explicitly: ``repr()`` of a one-member
    tuple is ``('A',)``, whose trailing comma is a SQL syntax error (found when the
    single-member ``RelationshipType`` migration failed on a real database)."""

    quoted = ", ".join(f"'{value}'" for value in values(enum_class))  # type: ignore[arg-type]
    return f"{column} IN ({quoted})"


def _ck(name: str, expression: str) -> CheckConstraint:
    # `conv` marks the name final so the naming convention does not re-template it.
    return CheckConstraint(expression, name=conv(name))


_NOW = func.now()


class Venue(Base):
    """M3.5.1. Own ``venue_id``; the MIC is a standardized attribute, not the key."""

    __tablename__ = "venues"
    __table_args__ = (_ck("ck_venues_lifecycle_valid", _in("lifecycle_status", LifecycleStatus)),)

    venue_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # Nullable only for provider/synthetic venues with no suitable ISO MIC.
    mic: Mapped[str | None] = mapped_column(String(4), unique=True, default=None)
    operating_mic: Mapped[str | None] = mapped_column(String(4), default=None)
    mic_type: Mapped[str | None] = mapped_column(String(16), default=None)
    name: Mapped[str] = mapped_column(Text)
    legal_entity_name: Mapped[str | None] = mapped_column(Text, default=None)
    lei: Mapped[str | None] = mapped_column(Text, default=None)
    market_category: Mapped[str | None] = mapped_column(Text, default=None)
    acronym: Mapped[str | None] = mapped_column(Text, default=None)
    country_code: Mapped[str | None] = mapped_column(String(2), default=None)
    city: Mapped[str | None] = mapped_column(Text, default=None)
    website: Mapped[str | None] = mapped_column(Text, default=None)
    lifecycle_status: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(Text)
    source_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class Issuer(Base):
    """M3.5.2."""

    __tablename__ = "issuers"
    __table_args__ = (
        _ck("ck_issuers_lifecycle_valid", _in("lifecycle_status", LifecycleStatus)),
        Index("ix_issuers_normalized_name", "normalized_name"),
    )

    issuer_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    legal_name: Mapped[str] = mapped_column(Text)
    normalized_name: Mapped[str] = mapped_column(Text)
    country_code: Mapped[str | None] = mapped_column(String(2), default=None)
    lifecycle_status: Mapped[str] = mapped_column(
        Text, default=LifecycleStatus.ACTIVE.value, server_default=LifecycleStatus.ACTIVE.value
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class IssuerIdentifier(Base):
    __tablename__ = "issuer_identifiers"
    __table_args__ = (
        UniqueConstraint("id_type", "id_value", "source_id", name="uq_issuer_identifiers_natural"),
        _ck("ck_issuer_identifiers_type_valid", _in("id_type", IssuerIdentifierType)),
        Index("ix_issuer_identifiers_issuer_id", "issuer_id"),
    )

    issuer_identifier_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4
    )
    issuer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("issuers.issuer_id"))
    id_type: Mapped[str] = mapped_column(Text)
    id_value: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(Text)
    valid_from: Mapped[date | None] = mapped_column(Date, default=None)
    valid_to: Mapped[date | None] = mapped_column(Date, default=None)


class Instrument(Base):
    """M3.5.3. ``instrument_id`` is the identity; ``display_symbol`` is not."""

    __tablename__ = "instruments"
    __table_args__ = (
        _ck("ck_instruments_type_valid", _in("instrument_type", InstrumentType)),
        _ck("ck_instruments_lifecycle_valid", _in("lifecycle_status", LifecycleStatus)),
        _ck(
            "ck_instruments_confidence_range",
            "classification_confidence >= 0 AND classification_confidence <= 1",
        ),
        Index("ix_instruments_lifecycle_status", "lifecycle_status"),
        Index("ix_instruments_instrument_type", "instrument_type"),
        Index("ix_instruments_primary_venue_id", "primary_venue_id"),
    )

    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    instrument_type: Mapped[str] = mapped_column(Text)
    display_symbol: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(Text)
    primary_venue_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("venues.venue_id"), default=None
    )
    currency: Mapped[str | None] = mapped_column(String(16), default=None)
    base_currency: Mapped[str | None] = mapped_column(String(16), default=None)
    quote_currency: Mapped[str | None] = mapped_column(String(16), default=None)
    lifecycle_status: Mapped[str] = mapped_column(Text)
    active_from: Mapped[date | None] = mapped_column(Date, default=None)
    inactive_from: Mapped[date | None] = mapped_column(Date, default=None)
    maturity_date: Mapped[date | None] = mapped_column(Date, default=None)
    test_instrument: Mapped[bool] = mapped_column(default=False, server_default="false")
    classification_source: Mapped[str] = mapped_column(Text)
    classification_confidence: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class IssuerInstrumentLink(Base):
    """M3.5.4 (see the module docstring for the surrogate-key deviation)."""

    __tablename__ = "issuer_instrument_links"
    __table_args__ = (
        UniqueConstraint(
            "issuer_id",
            "instrument_id",
            "relationship_type",
            "valid_from",
            name="uq_issuer_instrument_links_natural",
            postgresql_nulls_not_distinct=True,
        ),
        _ck("ck_issuer_instrument_links_type_valid", _in("relationship_type", RelationshipType)),
        Index("ix_issuer_instrument_links_instrument_id", "instrument_id"),
    )

    link_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    issuer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("issuers.issuer_id"))
    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("instruments.instrument_id"))
    relationship_type: Mapped[str] = mapped_column(Text)
    valid_from: Mapped[date | None] = mapped_column(Date, default=None)
    valid_to: Mapped[date | None] = mapped_column(Date, default=None)


class InstrumentIdentifier(Base):
    """M3.5.5. Only identifiers actually received from a source."""

    __tablename__ = "instrument_identifiers"
    __table_args__ = (
        UniqueConstraint(
            "instrument_id",
            "id_type",
            "id_value",
            "source_id",
            "valid_from",
            name="uq_instrument_identifiers_natural",
            postgresql_nulls_not_distinct=True,
        ),
        _ck("ck_instrument_identifiers_type_valid", _in("id_type", IdentifierType)),
        Index("ix_instrument_identifiers_lookup", "id_type", "id_value"),
    )

    instrument_identifier_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("instruments.instrument_id"))
    id_type: Mapped[str] = mapped_column(Text)
    id_value: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(Text)
    valid_from: Mapped[date | None] = mapped_column(Date, default=None)
    valid_to: Mapped[date | None] = mapped_column(Date, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class InstrumentAlias(Base):
    """M3.5.6. Valid-from/valid-to ranges keep former symbols resolvable."""

    __tablename__ = "instrument_aliases"
    __table_args__ = (
        _ck("ck_instrument_aliases_type_valid", _in("alias_type", AliasType)),
        Index("ix_instrument_aliases_normalized_alias", "normalized_alias"),
        Index("ix_instrument_aliases_instrument_id", "instrument_id"),
    )

    alias_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("instruments.instrument_id"))
    alias_type: Mapped[str] = mapped_column(Text)
    alias_value: Mapped[str] = mapped_column(Text)
    normalized_alias: Mapped[str] = mapped_column(Text)
    venue_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("venues.venue_id"), default=None
    )
    source_id: Mapped[str] = mapped_column(Text)
    valid_from: Mapped[date | None] = mapped_column(Date, default=None)
    valid_to: Mapped[date | None] = mapped_column(Date, default=None)
    is_primary: Mapped[bool] = mapped_column(default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class ProviderInstrument(Base):
    """M3.5.7. Provider availability is temporal and never deletes identity."""

    __tablename__ = "provider_instruments"
    __table_args__ = (
        UniqueConstraint(
            "provider_id",
            "provider_symbol",
            "provider_asset_id",
            name="uq_provider_instruments_natural",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_provider_instruments_instrument_id", "instrument_id"),
    )

    provider_instrument_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, primary_key=True, default=uuid.uuid4
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("instruments.instrument_id"))
    provider_id: Mapped[str] = mapped_column(Text)
    provider_symbol: Mapped[str] = mapped_column(Text)
    provider_asset_id: Mapped[str | None] = mapped_column(Text, default=None)
    provider_exchange: Mapped[str | None] = mapped_column(Text, default=None)
    provider_asset_class: Mapped[str | None] = mapped_column(Text, default=None)
    provider_status: Mapped[str | None] = mapped_column(Text, default=None)
    tradable: Mapped[bool | None] = mapped_column(default=None)
    data_available: Mapped[bool | None] = mapped_column(default=None)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, default=dict, server_default="{}"
    )
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SourceSnapshot(Base):
    """M3.5.8. Immutable record of one retrieved raw file."""

    __tablename__ = "source_snapshots"
    __table_args__ = (
        _ck("ck_source_snapshots_status_valid", _in("ingest_status", IngestStatus)),
        _ck(
            "ck_source_snapshots_sha256_shape",
            "content_sha256 ~ '^[0-9a-f]{64}$'",
        ),
        Index("ix_source_snapshots_source_retrieved", "source_id", "retrieved_at"),
        Index("ix_source_snapshots_source_sha", "source_id", "content_sha256"),
    )

    snapshot_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_id: Mapped[str] = mapped_column(Text)
    source_uri: Mapped[str] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    effective_date: Mapped[date | None] = mapped_column(Date, default=None)
    content_sha256: Mapped[str] = mapped_column(String(64))
    byte_length: Mapped[int] = mapped_column()
    storage_path: Mapped[str] = mapped_column(Text)
    http_etag: Mapped[str | None] = mapped_column(Text, default=None)
    http_last_modified: Mapped[str | None] = mapped_column(Text, default=None)
    parser_id: Mapped[str] = mapped_column(Text)
    parser_version: Mapped[str] = mapped_column(Text)
    ingest_status: Mapped[str] = mapped_column(Text)
    record_count: Mapped[int | None] = mapped_column(default=None)
    error_summary: Mapped[str | None] = mapped_column(Text, default=None)


class InstrumentSourceRecord(Base):
    """M3.5.9. Staging only: a parser never writes canonical identity tables."""

    __tablename__ = "instrument_source_records"
    __table_args__ = (
        Index("ix_instrument_source_records_snapshot_id", "snapshot_id"),
        Index("ix_instrument_source_records_source_key", "source_id", "source_key"),
    )

    source_record_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    snapshot_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("source_snapshots.snapshot_id"))
    source_id: Mapped[str] = mapped_column(Text)
    source_key: Mapped[str] = mapped_column(Text)
    raw_record: Mapped[dict[str, Any]] = mapped_column(JSONB)
    parsed_symbol: Mapped[str | None] = mapped_column(Text, default=None)
    parsed_name: Mapped[str | None] = mapped_column(Text, default=None)
    parsed_type: Mapped[str | None] = mapped_column(Text, default=None)
    parsed_exchange: Mapped[str | None] = mapped_column(Text, default=None)
    parsed_status: Mapped[str | None] = mapped_column(Text, default=None)
    parser_warnings: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class InstrumentStatusEvent(Base):
    """M3.5.10. ``effective_at`` is never fabricated from a current-state snapshot."""

    __tablename__ = "instrument_status_events"
    __table_args__ = (
        _ck("ck_instrument_status_events_type_valid", _in("event_type", StatusEventType)),
        Index("ix_instrument_status_events_instrument_id", "instrument_id", "observed_at"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("instruments.instrument_id"))
    event_type: Mapped[str] = mapped_column(Text)
    effective_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_id: Mapped[str] = mapped_column(Text)
    source_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("source_snapshots.snapshot_id"), default=None
    )
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class InstrumentReconciliationCandidate(Base):
    """M3.5.11. Name similarity alone never justifies an automatic merge."""

    __tablename__ = "instrument_reconciliation_candidates"
    __table_args__ = (
        _ck("ck_reconciliation_candidates_type_valid", _in("candidate_type", CandidateType)),
        _ck("ck_reconciliation_candidates_status_valid", _in("status", CandidateStatus)),
    )

    candidate_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    old_instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("instruments.instrument_id"), default=None
    )
    new_source_record_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("instrument_source_records.source_record_id"), default=None
    )
    candidate_type: Mapped[str] = mapped_column(Text)
    score: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, default=CandidateStatus.PENDING.value)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class InstrumentRedirect(Base):
    """M3.5.12. The old ID stays resolvable after a canonical merge."""

    __tablename__ = "instrument_redirects"
    __table_args__ = (
        _ck("ck_instrument_redirects_not_self", "old_instrument_id <> new_instrument_id"),
    )

    # Deliberately no FK on old_instrument_id: the old row may be retired.
    old_instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    new_instrument_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("instruments.instrument_id")
    )
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class InstrumentSearchDocument(Base):
    """M3.11.3. A rebuildable projection of canonical state, never a source of truth:
    ``rebuild-search-index`` recreates every row from the identity tables."""

    __tablename__ = "instrument_search_documents"
    __table_args__ = (
        Index("idx_instrument_search_symbol_exact", "normalized_symbol"),
        Index(
            "idx_instrument_search_symbol_trgm",
            "normalized_symbol",
            postgresql_using="gin",
            postgresql_ops={"normalized_symbol": "gin_trgm_ops"},
        ),
        Index(
            "idx_instrument_search_name_trgm",
            "normalized_name",
            postgresql_using="gin",
            postgresql_ops={"normalized_name": "gin_trgm_ops"},
        ),
    )

    instrument_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("instruments.instrument_id"), primary_key=True
    )
    primary_symbol: Mapped[str] = mapped_column(Text)
    normalized_symbol: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(Text)
    normalized_name: Mapped[str] = mapped_column(Text)
    instrument_type: Mapped[str] = mapped_column(Text)
    market_mic: Mapped[str | None] = mapped_column(String(4), default=None)
    country_code: Mapped[str | None] = mapped_column(String(2), default=None)
    lifecycle_status: Mapped[str] = mapped_column(Text)
    provider_count: Mapped[int] = mapped_column(default=0, server_default="0")
    test_instrument: Mapped[bool] = mapped_column(default=False, server_default="false")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InstrumentSearchAlias(Base):
    __tablename__ = "instrument_search_aliases"
    __table_args__ = (
        Index(
            "idx_instrument_search_alias_trgm",
            "normalized_alias",
            postgresql_using="gin",
            postgresql_ops={"normalized_alias": "gin_trgm_ops"},
        ),
        Index("idx_instrument_search_alias_exact", "normalized_alias"),
    )

    instrument_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("instruments.instrument_id"), primary_key=True
    )
    normalized_alias: Mapped[str] = mapped_column(Text, primary_key=True)
    alias_type: Mapped[str] = mapped_column(Text, primary_key=True)


class SourceHealth(Base):
    """M3.15. One row per source: what the last check saw, independent of the canonical master
    (last-known-good: a failing source never touches instruments, only this row)."""

    __tablename__ = "source_health"
    __table_args__ = (
        _ck(
            "ck_source_health_state_valid",
            "state IN ('HEALTHY', 'FAILED', 'BLOCKED', 'NEVER_SYNCED')",
        ),
    )

    source_id: Mapped[str] = mapped_column(Text, primary_key=True)
    state: Mapped[str] = mapped_column(Text)
    last_checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_error: Mapped[str | None] = mapped_column(Text, default=None)
    consecutive_failures: Mapped[int] = mapped_column(default=0, server_default="0")
    last_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    record_count: Mapped[int | None] = mapped_column(default=None)
    content_sha256: Mapped[str | None] = mapped_column(String(64), default=None)
    parser_version: Mapped[str | None] = mapped_column(Text, default=None)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
