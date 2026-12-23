"""M9 tables (M9.9, M9.11, M9.12, M9.18, M9.33): sources, raw observations, news items and their
revisions, market events.

A NEWS ITEM is one source's published item; a MARKET EVENT is the real-world thing that may have
many items about it (M9.10). They are different tables and never merged. Evidence is never
overwritten: a change to an item adds a revision, and ``first_observed_at`` (the moment our
collector first saw it, which is what backtests use) is written once.

Times use ``timestamptz``. A publisher's own timestamp is stored with its original text, declared
zone and confidence (M9.13); where the text gave no zone the UTC column is NULL rather than a guess.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from trading_platform.db.base import Base
from trading_platform.news.taxonomy import (
    ALIAS_KINDS,
    CONFIDENCES,
    DISCOVERY_CLASSES,
    DISCOVERY_TIMESPANS,
    ENTITY_TYPES,
    EVENT_TYPES,
    LINK_METHODS,
    MACRO_KINDS,
    MACRO_SOURCE_KINDS,
    MACRO_UNITS,
    QUERY_ORIGINS,
    SCHEDULE_PRECISIONS,
    SCHEDULE_STATUSES,
    SEASONAL_ADJUSTMENTS,
)

_NOW = func.now()
AUTHORITY_CLASSES = (
    "PRIMARY_REGULATOR",
    "PRIMARY_CENTRAL_BANK",
    "PRIMARY_STATISTICS",
    "PRIMARY_ISSUER",
    "NEWS_PUBLISHER",
    "NEWS_AGGREGATOR",
    "OTHER",
)
ITEM_STATUSES = ("ACTIVE", "UPDATED", "CORRECTED", "RETRACTED", "DELETED_AT_SOURCE")
# M9.18: who says the status changed. The collector only ever sees a publisher change the text of an
# item (UPDATED); a correction, retraction or deletion is a judgement a person records, with a note.
REVISION_BASES = ("PUBLISHER_FEED", "OPERATOR")
RECORDED_STATUSES = ("CORRECTED", "RETRACTED", "DELETED_AT_SOURCE")
COPYRIGHT_POLICIES = ("METADATA_ONLY", "STORE_PAYLOAD")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class NewsSource(Base):
    """M9 step 2: the source registry. ``declared_timezone`` is what the source's own documentation
    says its bare local times are in (applied only when a timestamp carries no zone)."""

    __tablename__ = "news_sources"
    __table_args__ = (
        CheckConstraint(_in("authority_class", AUTHORITY_CLASSES), name="authority"),
        CheckConstraint(_in("copyright_policy", COPYRIGHT_POLICIES), name="copyright_policy"),
    )

    source_id: Mapped[str] = mapped_column(Text, primary_key=True)
    display_name: Mapped[str] = mapped_column(Text)
    authority_class: Mapped[str] = mapped_column(Text)
    declared_timezone: Mapped[str | None] = mapped_column(Text, default=None)
    # M9.9: metadata, hashes and URLs by default; the full payload only where rights permit
    copyright_policy: Mapped[str] = mapped_column(
        Text, default="METADATA_ONLY", server_default="METADATA_ONLY"
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class RawNewsObservation(Base):
    """M9.9: one sighting of one item, exactly as fetched. Immutable. ``payload_ref`` is the
    content-addressed path of the stored bytes, and is NULL when the source's copyright policy keeps
    only the hash."""

    __tablename__ = "raw_news_observations"
    __table_args__ = (
        Index("ix_raw_news_observations_source_item", "source_id", "source_item_id"),
        Index("ix_raw_news_observations_sha256", "payload_sha256"),
    )

    observation_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_id: Mapped[str] = mapped_column(Text, ForeignKey("news_sources.source_id"))
    source_item_id: Mapped[str | None] = mapped_column(Text, default=None)
    fetched_url: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    http_status: Mapped[int] = mapped_column(Integer)
    content_type: Mapped[str | None] = mapped_column(Text, default=None)
    payload_sha256: Mapped[str] = mapped_column(Text)
    byte_length: Mapped[int] = mapped_column(BigInteger)
    payload_ref: Mapped[str | None] = mapped_column(Text, default=None)


class NewsItem(Base):
    """M9.11: the CURRENT state of one source's item. History lives in ``news_revisions``."""

    __tablename__ = "news_items"
    __table_args__ = (
        CheckConstraint(_in("status", ITEM_STATUSES), name="status"),
        CheckConstraint(_in("authority_class", AUTHORITY_CLASSES), name="authority"),
        CheckConstraint("first_observed_at <= last_observed_at", name="observation_order"),
        UniqueConstraint("source_id", "source_item_id", name="uq_news_items_source_item"),
        # an item with no id of its own is identified by its URL within its source
        Index(
            "uq_news_items_source_url_when_no_id",
            "source_id",
            "canonical_url",
            unique=True,
            postgresql_where=text("source_item_id IS NULL AND canonical_url IS NOT NULL"),
        ),
        Index("ix_news_items_first_observed", "first_observed_at"),
        Index("ix_news_items_title_hash", "title_hash"),
    )

    news_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_id: Mapped[str] = mapped_column(Text, ForeignKey("news_sources.source_id"))
    source_item_id: Mapped[str | None] = mapped_column(Text, default=None)
    canonical_url: Mapped[str | None] = mapped_column(Text, default=None)
    title: Mapped[str] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text, default=None)
    language: Mapped[str | None] = mapped_column(Text, default=None)
    # M9.13: the publisher's claim, kept with how far it can be trusted
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    published_at_original: Mapped[str | None] = mapped_column(Text, default=None)
    published_at_confidence: Mapped[str | None] = mapped_column(Text, default=None)
    source_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    # M9.0: first_observed_at is what backtests use; it is written once and never moved
    first_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    authority_class: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(Text)
    title_hash: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="ACTIVE", server_default="ACTIVE")
    current_revision: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    flags: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )


class NewsRevision(Base):
    """M9.18: every published version of an item, kept. A correction or retraction adds a row; the
    original claim and when it became available stay on record. ``status`` is the item's status AS
    OF this version, so a past view can show it without reading the item's present state."""

    __tablename__ = "news_revisions"
    __table_args__ = (
        UniqueConstraint("news_id", "revision_number", name="uq_news_revisions_number"),
        CheckConstraint(_in("status", ITEM_STATUSES), name="revision_status"),
        CheckConstraint(_in("basis", REVISION_BASES), name="revision_basis"),
        Index("ix_news_revisions_news", "news_id"),
    )

    news_revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    news_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("news_items.news_id"))
    revision_number: Mapped[int] = mapped_column(Integer)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    title: Mapped[str] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text, default=None)
    content_hash: Mapped[str] = mapped_column(Text)
    source_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    observation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("raw_news_observations.observation_id"), default=None
    )
    status: Mapped[str] = mapped_column(Text, default="ACTIVE", server_default="ACTIVE")
    basis: Mapped[str] = mapped_column(
        Text, default="PUBLISHER_FEED", server_default="PUBLISHER_FEED"
    )
    # why a person recorded a status change; empty for what the collector saw
    note: Mapped[str | None] = mapped_column(Text, default=None)


RUN_OUTCOMES = (
    "OK",
    "NOT_MODIFIED",
    "FETCH_FAILED",
    "PARSE_FAILED",
    "CIRCUIT_OPEN",
)


class SourceCursor(Base):
    """M9.33, M9.37: where one feed stands. The conditional-request validators (so an unchanged feed
    costs a ``304``), the last good poll and the last new item (source health, M9.38), and the
    circuit breaker: after repeated failures polling pauses until ``circuit_open_until``, and a
    refusal (401/403) pauses it for long without retrying."""

    __tablename__ = "source_cursors"

    source_id: Mapped[str] = mapped_column(
        Text, ForeignKey("news_sources.source_id"), primary_key=True
    )
    feed_url: Mapped[str] = mapped_column(Text, primary_key=True)
    etag: Mapped[str | None] = mapped_column(Text, default=None)
    last_modified: Mapped[str | None] = mapped_column(Text, default=None)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_new_item_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_http_status: Mapped[int | None] = mapped_column(Integer, default=None)
    last_error: Mapped[str | None] = mapped_column(Text, default=None)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    circuit_open_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )


class NewsIngestionRun(Base):
    """M9.33, M9.37: one poll of one feed, whatever happened. The rows whose outcome is a failure
    are the dead-letter record: what failed, when, with which status and, for a parse failure, the
    hash of the bytes that could not be read."""

    __tablename__ = "news_ingestion_runs"
    __table_args__ = (
        CheckConstraint(_in("outcome", RUN_OUTCOMES), name="outcome"),
        Index("ix_news_ingestion_runs_source_started", "source_id", "started_at"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source_id: Mapped[str] = mapped_column(Text, ForeignKey("news_sources.source_id"))
    feed_url: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    outcome: Mapped[str] = mapped_column(Text)
    http_status: Mapped[int | None] = mapped_column(Integer, default=None)
    items_seen: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    items_new: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    items_revised: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    items_skipped: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    payload_sha256: Mapped[str | None] = mapped_column(Text, default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    latency_ms: Mapped[int | None] = mapped_column(Integer, default=None)


class MarketEvent(Base):
    """M9.12: the underlying real-world event, as distinct from any one item about it. So far only
    SEC filings create these, from a structured form type (M9.5); clustering several publishers'
    items into one event comes later (M9.17)."""

    __tablename__ = "market_events"
    __table_args__ = (
        CheckConstraint(_in("event_type", EVENT_TYPES), name="event_type"),
        CheckConstraint(_in("confidence", CONFIDENCES), name="confidence"),
        Index("ix_market_events_time", "event_time"),
        # an item is the primary source of at most one event: the news feed shows its type
        Index(
            "uq_market_events_primary_item",
            "primary_source_news_id",
            unique=True,
            postgresql_where=text("primary_source_news_id IS NOT NULL"),
        ),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    event_type: Mapped[str] = mapped_column(Text)
    event_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    first_public_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confidence: Mapped[str] = mapped_column(Text)  # categorical, never a fabricated probability
    primary_source_news_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("news_items.news_id"), default=None
    )
    status: Mapped[str] = mapped_column(Text, default="ACTIVE", server_default="ACTIVE")
    # how the type was decided (M9.20): the rule that produced it, and the taxonomy it is a member
    # of, so a wrong rule can be found and the events it typed re-examined
    classification_rule: Mapped[str | None] = mapped_column(Text, default=None)
    taxonomy_version: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class MarketEventNews(Base):
    __tablename__ = "market_event_news"

    event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("market_events.event_id"), primary_key=True
    )
    news_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("news_items.news_id"), primary_key=True
    )


class EventEntityLink(Base):
    """M9.19, M9.33: which company or instrument an event is about, and HOW we know. One live row
    per entity; ``method`` is the rung of the M9.19 ladder that produced it, and ``matched_value``
    is what was matched (the CIK the source named, say). Exactly one of ``issuer_id`` and
    ``instrument_id`` is set, matching ``entity_type``.

    A wrong link is RETRACTED, never deleted (M9.17): ``retracted_at`` and ``retraction_note`` say
    when and why, and a view before that moment still shows it. A retracted link does not count
    toward the one-live-row rule, so the right entity can be linked afterwards."""

    __tablename__ = "event_entity_links"
    __table_args__ = (
        CheckConstraint(_in("entity_type", ENTITY_TYPES), name="entity_type"),
        CheckConstraint(_in("method", LINK_METHODS), name="method"),
        CheckConstraint(
            "(entity_type = 'ISSUER') = (issuer_id IS NOT NULL) "
            "AND (entity_type = 'INSTRUMENT') = (instrument_id IS NOT NULL)",
            name="one_entity",
        ),
        CheckConstraint(
            "(retracted_at IS NULL) = (retraction_note IS NULL)", name="retraction_has_a_note"
        ),
        Index(
            "uq_event_entity_links_issuer",
            "event_id",
            "issuer_id",
            unique=True,
            postgresql_where=text("issuer_id IS NOT NULL AND retracted_at IS NULL"),
        ),
        Index(
            "uq_event_entity_links_instrument",
            "event_id",
            "instrument_id",
            unique=True,
            postgresql_where=text("instrument_id IS NOT NULL AND retracted_at IS NULL"),
        ),
        Index("ix_event_entity_links_issuer", "issuer_id"),
        Index("ix_event_entity_links_instrument", "instrument_id"),
    )

    link_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("market_events.event_id"))
    entity_type: Mapped[str] = mapped_column(Text)
    issuer_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("issuers.issuer_id"), default=None
    )
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("instruments.instrument_id"), default=None
    )
    method: Mapped[str] = mapped_column(Text)
    matched_value: Mapped[str | None] = mapped_column(Text, default=None)
    resolver_version: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    # why a person added the link (a manual link only)
    note: Mapped[str | None] = mapped_column(Text, default=None)
    retracted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    retraction_note: Mapped[str | None] = mapped_column(Text, default=None)


class EntityAlias(Base):
    """M9.19, M9.33: a name a company or instrument goes by in text. "Aliases ... require effective
    dates", so ``valid_from`` is required and ``valid_to`` (the last day it applied) is empty while
    the name is still in use. Exactly one of ``issuer_id`` and ``instrument_id`` is set.

    ``ambiguous`` marks a name that is also an ordinary word or another thing's name ("Target",
    "Block"): it links an event only when something else in the same text names the same entity.
    ``basis`` says where the name comes from, so a reviewer can check it. An alias is never deleted;
    ``retire`` ends it (``valid_to``) and the row stays, because links it made cite it."""

    __tablename__ = "entity_aliases"
    __table_args__ = (
        CheckConstraint(_in("entity_type", ENTITY_TYPES), name="entity_type"),
        CheckConstraint(_in("kind", ALIAS_KINDS), name="kind"),
        CheckConstraint(
            "(entity_type = 'ISSUER') = (issuer_id IS NOT NULL) "
            "AND (entity_type = 'INSTRUMENT') = (instrument_id IS NOT NULL)",
            name="one_entity",
        ),
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="valid_range"),
        CheckConstraint("btrim(alias) <> '' AND btrim(normalized_alias) <> ''", name="has_text"),
        CheckConstraint("btrim(basis) <> ''", name="has_basis"),
        Index(
            "uq_entity_aliases_name",
            "normalized_alias",
            "entity_type",
            text("coalesce(issuer_id, instrument_id)"),
            "valid_from",
            unique=True,
        ),
        Index("ix_entity_aliases_normalized", "normalized_alias"),
    )

    alias_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    entity_type: Mapped[str] = mapped_column(Text)
    issuer_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("issuers.issuer_id"), default=None
    )
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("instruments.instrument_id"), default=None
    )
    alias: Mapped[str] = mapped_column(Text)
    normalized_alias: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    ambiguous: Mapped[bool] = mapped_column(default=False, server_default="false")
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date, default=None)
    basis: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class ScheduledEvent(Base):
    """M9.22, M9.33: one entry in the calendar of things that are going to happen (an FOMC meeting,
    a CPI release, a known earnings date, a KAP expected reporting window). The row is only the
    stable identity; WHEN it is scheduled for, and whether that is firm, lives in its revisions,
    because a calendar changes and a backtest must not read today's corrected calendar as if it
    were known earlier. ``calendar_key`` is the name a person gave it and never changes."""

    __tablename__ = "scheduled_events"
    __table_args__ = (
        CheckConstraint(_in("expected_event_type", EVENT_TYPES), name="expected_event_type"),
        CheckConstraint("calendar_key ~ '^[a-z0-9][a-z0-9._-]{0,99}$'", name="calendar_key"),
        CheckConstraint("btrim(title) <> ''", name="has_title"),
        UniqueConstraint("calendar_key", name="uq_scheduled_events_calendar_key"),
    )

    scheduled_event_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    calendar_key: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    # the kind of event this is expected to become (M9.20), when known
    expected_event_type: Mapped[str | None] = mapped_column(Text, default=None)
    issuer_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("issuers.issuer_id"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class ScheduledEventRevision(Base):
    """M9.22, M9.33: what the calendar said about one entry, from the moment this system recorded
    it. Revisions are appended and never edited: ``observed_at`` is when it was recorded (it cannot
    be backdated), so a view as of T shows the latest revision with ``observed_at <= T``.

    ``window_end`` is empty for an exact moment and later than ``window_start`` for a window.
    ``basis`` says where the schedule comes from; ``source_published_at`` is when the publisher
    says it published it, which is a claim and not when this system learned it."""

    __tablename__ = "scheduled_event_revisions"
    __table_args__ = (
        CheckConstraint(_in("status", SCHEDULE_STATUSES), name="status"),
        CheckConstraint(_in("time_precision", SCHEDULE_PRECISIONS), name="time_precision"),
        CheckConstraint("(time_precision = 'EXACT') = (window_end IS NULL)", name="precision_end"),
        CheckConstraint("window_end IS NULL OR window_end > window_start", name="window_order"),
        CheckConstraint("revision_number >= 1", name="revision_number"),
        CheckConstraint("btrim(basis) <> ''", name="has_basis"),
        CheckConstraint("source_url IS NULL OR source_url ~ '^https://'", name="https_url"),
        UniqueConstraint(
            "scheduled_event_id", "revision_number", name="uq_scheduled_event_revisions_number"
        ),
        Index("ix_scheduled_event_revisions_observed", "scheduled_event_id", "observed_at"),
    )

    revision_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    scheduled_event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("scheduled_events.scheduled_event_id")
    )
    revision_number: Mapped[int] = mapped_column(Integer)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    time_precision: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    basis: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text, default=None)
    source_published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    note: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class NewsDiscoveryQuery(Base):
    """M9.8, M9.33: one standing question put to a discovery source (GDELT), of a named class.

    A query is never "everything": it has terms, a bounded look-back and a bounded size, and a class
    that decides when it runs if there is not time for all. Discovery finds URLs to look at; what it
    finds is never an authority (``news/discovery.py``). An AI may make queries of the research
    class only, and what they find enters as a research candidate. Nothing here is deleted: a query
    is disabled, with a note, and its rows stay."""

    __tablename__ = "news_discovery_queries"
    __table_args__ = (
        CheckConstraint(_in("query_class", DISCOVERY_CLASSES), name="query_class"),
        CheckConstraint(_in("timespan", DISCOVERY_TIMESPANS), name="timespan"),
        CheckConstraint(_in("origin", QUERY_ORIGINS), name="origin"),
        CheckConstraint("max_records BETWEEN 1 AND 250", name="max_records"),
        CheckConstraint("interval_minutes >= 15", name="interval"),
        CheckConstraint("btrim(query_text) <> '' AND length(query_text) <= 200", name="query_text"),
        CheckConstraint(
            "origin = 'PERSON' OR query_class = 'AI_RESEARCH'", name="ai_research_only"
        ),
        CheckConstraint("(enabled) = (disabled_at IS NULL)", name="disabled_has_a_time"),
        UniqueConstraint(
            "query_class",
            "query_text",
            "domain",
            name="uq_news_discovery_queries_query",
            postgresql_nulls_not_distinct=True,
        ),
    )

    query_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    query_class: Mapped[str] = mapped_column(Text)
    query_text: Mapped[str] = mapped_column(Text)
    domain: Mapped[str | None] = mapped_column(Text, default=None)
    timespan: Mapped[str] = mapped_column(Text)
    max_records: Mapped[int] = mapped_column(Integer)
    interval_minutes: Mapped[int] = mapped_column(Integer)
    origin: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text, default=None)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    disabled_note: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class MacroReleaseValue(Base):
    """M9.23, M9.33: one number from a macro release, or one consensus for it. Append-only: a value
    that is later revised is a NEW row, and a view as of T shows the latest row recorded by T
    (``observed_at`` is when this system recorded it and cannot be backdated).

    ``release_period`` is the period the RELEASE is about; ``period`` is the period THIS value is
    about (the same for an ACTUAL and a CONSENSUS; the period before for PREVIOUS and
    REVISED_PREVIOUS). ``release_time`` is when the source published it (for a consensus, the moment
    the forecast was taken). A consensus is a separate source's forecast, written by a person with a
    named provider and never by a model (M9.23: "AI must never invent consensus")."""

    __tablename__ = "macro_release_values"
    __table_args__ = (
        CheckConstraint(_in("kind", MACRO_KINDS), name="kind"),
        CheckConstraint(_in("unit", MACRO_UNITS), name="unit"),
        CheckConstraint(
            _in("seasonal_adjustment", SEASONAL_ADJUSTMENTS), name="seasonal_adjustment"
        ),
        CheckConstraint(_in("source_kind", MACRO_SOURCE_KINDS), name="source_kind"),
        CheckConstraint(_in("origin", QUERY_ORIGINS), name="origin"),
        CheckConstraint("series_key ~ '^[a-z0-9][a-z0-9._-]{0,99}$'", name="series_key"),
        CheckConstraint("period_end >= period_start", name="period_order"),
        # an actual and a consensus are about the period of their own release
        CheckConstraint(
            "kind NOT IN ('ACTUAL', 'CONSENSUS') OR period = release_period",
            name="own_release_period",
        ),
        CheckConstraint("btrim(basis) <> '' AND btrim(source_name) <> ''", name="has_a_source"),
        CheckConstraint("source_url IS NULL OR source_url ~ '^https://'", name="https_url"),
        CheckConstraint(
            "(kind = 'CONSENSUS') = (source_kind = 'CONSENSUS_PROVIDER')",
            name="source_matches_kind",
        ),
        # M9.23: a model never writes a consensus
        CheckConstraint("kind <> 'CONSENSUS' OR origin = 'PERSON'", name="consensus_is_a_persons"),
        CheckConstraint(
            "kind = 'CONSENSUS' OR source_url IS NOT NULL OR news_id IS NOT NULL",
            name="official_value_says_where",
        ),
        UniqueConstraint(
            "series_key",
            "kind",
            "release_period",
            "period",
            "source_name",
            "observed_at",
            name="uq_macro_release_values_record",
        ),
        Index("ix_macro_release_values_series", "series_key", "release_time"),
    )

    value_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    series_key: Mapped[str] = mapped_column(Text)
    release_period: Mapped[str] = mapped_column(Text)
    period: Mapped[str] = mapped_column(Text)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(Text)
    value: Mapped[Decimal] = mapped_column(Numeric(30, 10))
    unit: Mapped[str] = mapped_column(Text)
    seasonal_adjustment: Mapped[str] = mapped_column(Text)
    release_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    scheduled_event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("scheduled_events.scheduled_event_id"), default=None
    )
    news_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("news_items.news_id"), default=None
    )
    source_kind: Mapped[str] = mapped_column(Text)
    source_name: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text, default=None)
    basis: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(Text, default="PERSON", server_default="PERSON")
    note: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


__all__ = [
    "MacroReleaseValue",
    "NewsDiscoveryQuery",
    "NewsSource",
    "RawNewsObservation",
    "NewsItem",
    "NewsRevision",
    "MarketEvent",
    "MarketEventNews",
    "EventEntityLink",
    "EntityAlias",
    "ScheduledEvent",
    "ScheduledEventRevision",
    "SourceCursor",
    "NewsIngestionRun",
]


class NewsDisplaySettings(Base):
    """One row per owner who changed the storage setting. No row means the default; a row with a
    NULL ``shrink_after_days`` means never shorten."""

    __tablename__ = "news_display_settings"
    __table_args__ = (
        CheckConstraint(
            "shrink_after_days IS NULL OR shrink_after_days BETWEEN 1 AND 365",
            name="shrink_days_range",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    shrink_after_days: Mapped[int | None] = mapped_column(Integer, default=None)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
