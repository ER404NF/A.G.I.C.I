"""PostgreSQL metadata for market data (M4.43, M4.50-M4.52, M4.59-M4.60, M4.88).

PostgreSQL holds only small, mutable metadata; the bars themselves live in Parquet
(``parquet_store``). Times that are event times stay ``bigint`` epoch NANOSECONDS (M4.33) and
money stays ``numeric`` (M4.35). ``instrument_id`` is a foreign key to the M3 instrument master
where the spec names one; the ``latest_*`` tables deliberately are not: they are a coalesced
cache keyed by the id and rebuilt from the stream.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.naming import conv

from trading_platform.db.base import Base
from trading_platform.marketdata.corporate_actions import CorporateActionType
from trading_platform.marketdata.enums import (
    GapReason,
    GapStatus,
    MarketDataQuality,
    SessionKind,
)

_NOW = func.now()


def _in(column: str, enum_class: type) -> str:
    values = ", ".join(f"'{member.value}'" for member in enum_class)  # type: ignore[attr-defined]
    return f"{column} IN ({values})"


def _ck(name: str, expression: str) -> CheckConstraint:
    return CheckConstraint(expression, name=conv(name))


class MarketSession(Base):
    """M4.43. Calendar rows come from a source; holidays are never derived from weekdays."""

    __tablename__ = "market_sessions"
    __table_args__ = (_ck("ck_market_sessions_kind_valid", _in("session_kind", SessionKind)),)

    venue_group: Mapped[str] = mapped_column(Text, primary_key=True)
    session_date: Mapped[date] = mapped_column(Date, primary_key=True)
    session_kind: Mapped[str] = mapped_column(Text, primary_key=True)
    open_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    close_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_id: Mapped[str] = mapped_column(Text)
    source_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LatestMarketQuote(Base):
    __tablename__ = "latest_market_quotes"
    __table_args__ = (
        _ck("ck_latest_market_quotes_quality_valid", _in("quality", MarketDataQuality)),
    )

    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    provider_id: Mapped[str] = mapped_column(Text, primary_key=True)
    feed_id: Mapped[str] = mapped_column(Text, primary_key=True)
    bid_price: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    bid_size: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    ask_price: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    ask_size: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    event_time_ns: Mapped[int] = mapped_column(BigInteger)
    received_at_ns: Mapped[int] = mapped_column(BigInteger)
    quality: Mapped[str] = mapped_column(Text)


class LatestMarketTrade(Base):
    __tablename__ = "latest_market_trades"
    __table_args__ = (
        _ck("ck_latest_market_trades_quality_valid", _in("quality", MarketDataQuality)),
    )

    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    provider_id: Mapped[str] = mapped_column(Text, primary_key=True)
    feed_id: Mapped[str] = mapped_column(Text, primary_key=True)
    price: Mapped[Decimal] = mapped_column(Numeric)
    size: Mapped[Decimal] = mapped_column(Numeric)
    provider_trade_id: Mapped[str | None] = mapped_column(Text, default=None)
    event_time_ns: Mapped[int] = mapped_column(BigInteger)
    received_at_ns: Mapped[int] = mapped_column(BigInteger)
    quality: Mapped[str] = mapped_column(Text)


class LatestMarketBar(Base):
    __tablename__ = "latest_market_bars"
    __table_args__ = (
        _ck("ck_latest_market_bars_quality_valid", _in("quality", MarketDataQuality)),
    )

    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    provider_id: Mapped[str] = mapped_column(Text, primary_key=True)
    feed_id: Mapped[str] = mapped_column(Text, primary_key=True)
    timeframe_seconds: Mapped[int] = mapped_column(Integer, primary_key=True)
    bar_start_ns: Mapped[int] = mapped_column(BigInteger)
    bar_end_ns: Mapped[int] = mapped_column(BigInteger)
    open: Mapped[Decimal] = mapped_column(Numeric)
    high: Mapped[Decimal] = mapped_column(Numeric)
    low: Mapped[Decimal] = mapped_column(Numeric)
    close: Mapped[Decimal] = mapped_column(Numeric)
    volume: Mapped[Decimal] = mapped_column(Numeric)
    revision: Mapped[int] = mapped_column(Integer)
    settlement_state: Mapped[str] = mapped_column(Text)
    last_observed_at_ns: Mapped[int] = mapped_column(BigInteger)
    quality: Mapped[str] = mapped_column(Text)


class MarketDataIngestRun(Base):
    __tablename__ = "market_data_ingest_runs"

    ingest_run_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    provider_id: Mapped[str] = mapped_column(Text)
    feed_id: Mapped[str | None] = mapped_column(Text, default=None)
    data_kind: Mapped[str] = mapped_column(Text)
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, default=None)
    requested_start_ns: Mapped[int | None] = mapped_column(BigInteger, default=None)
    requested_end_ns: Mapped[int | None] = mapped_column(BigInteger, default=None)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    status: Mapped[str] = mapped_column(Text)
    request_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    row_count: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    warning_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    error_summary: Mapped[str | None] = mapped_column(Text, default=None)
    normalization_version: Mapped[str] = mapped_column(Text)


class MarketDataCoverage(Base):
    """M4.60. Coverage is NOT completeness: the gap table stays authoritative for known holes."""

    __tablename__ = "market_data_coverage"
    __table_args__ = (
        _ck("ck_market_data_coverage_quality_valid", _in("quality", MarketDataQuality)),
        _ck("ck_market_data_coverage_range", "coverage_start_ns < coverage_end_ns"),
    )

    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    provider_id: Mapped[str] = mapped_column(Text, primary_key=True)
    feed_id: Mapped[str] = mapped_column(Text, primary_key=True)
    data_kind: Mapped[str] = mapped_column(Text, primary_key=True)
    # ``-1`` / ``''`` stand for "not applicable": PostgreSQL primary keys cannot hold NULL
    timeframe_seconds: Mapped[int] = mapped_column(Integer, primary_key=True)
    adjustment_mode: Mapped[str] = mapped_column(Text, primary_key=True)
    coverage_start_ns: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    coverage_end_ns: Mapped[int] = mapped_column(BigInteger)
    quality: Mapped[str] = mapped_column(Text)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MarketDataGap(Base):
    __tablename__ = "market_data_gaps"
    __table_args__ = (
        _ck("ck_market_data_gaps_reason_valid", _in("reason", GapReason)),
        _ck("ck_market_data_gaps_status_valid", _in("status", GapStatus)),
        _ck("ck_market_data_gaps_range", "start_ns < end_ns"),
        Index(
            "ix_market_data_gaps_series",
            "instrument_id",
            "provider_id",
            "feed_id",
            "data_kind",
            "status",
        ),
        Index(
            "uq_market_data_gaps_window",
            "instrument_id",
            "provider_id",
            "feed_id",
            "data_kind",
            "timeframe_seconds",
            "start_ns",
            "end_ns",
            unique=True,
        ),
    )

    gap_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    instrument_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("instruments.instrument_id"))
    provider_id: Mapped[str] = mapped_column(Text)
    feed_id: Mapped[str] = mapped_column(Text)
    data_kind: Mapped[str] = mapped_column(Text)
    timeframe_seconds: Mapped[int] = mapped_column(Integer, default=-1, server_default="-1")
    start_ns: Mapped[int] = mapped_column(BigInteger)
    end_ns: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class MarketDataFile(Base):
    """M4.59. The manifest of published Parquet files; ``fsck`` compares disk against it."""

    __tablename__ = "market_data_files"
    __table_args__ = (
        _ck("ck_market_data_files_sha256_shape", "content_sha256 ~ '^[0-9a-f]{64}$'"),
        _ck("ck_market_data_files_range", "min_event_ns <= max_event_ns"),
        Index("ix_market_data_files_series", "data_kind", "provider_id", "feed_id"),
    )

    file_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    data_kind: Mapped[str] = mapped_column(Text)
    provider_id: Mapped[str] = mapped_column(Text)
    feed_id: Mapped[str] = mapped_column(Text)
    timeframe_seconds: Mapped[int] = mapped_column(Integer, default=-1, server_default="-1")
    partition_path: Mapped[str] = mapped_column(Text)
    file_path: Mapped[str] = mapped_column(Text, unique=True)
    content_sha256: Mapped[str] = mapped_column(String(64))
    row_count: Mapped[int] = mapped_column(BigInteger)
    min_event_ns: Mapped[int] = mapped_column(BigInteger)
    max_event_ns: Mapped[int] = mapped_column(BigInteger)
    schema_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    build_id: Mapped[str] = mapped_column(Text)


class ReferenceSeries(Base):
    """M4.53. A named reference series (ECB EUR/USD, UST par 10Y). Never an OHLC price."""

    __tablename__ = "reference_series"
    __table_args__ = (
        _ck("ck_reference_series_quality_valid", _in("quality", MarketDataQuality)),
        Index("uq_reference_series_key", "provider_id", "series_key", unique=True),
    )

    series_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    provider_id: Mapped[str] = mapped_column(Text)
    series_key: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(Text)
    semantic_kind: Mapped[str] = mapped_column(
        Text, default="REFERENCE", server_default="REFERENCE"
    )
    frequency: Mapped[str] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(Text)
    quality: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class ReferenceObservation(Base):
    """M4.53, M4.107, M4.108. The natural key is the observation DATE (never a made-up
    midnight); a changed value adds a revision and the old one is kept."""

    __tablename__ = "reference_observations"
    __table_args__ = (
        _ck("ck_reference_observations_quality_valid", _in("quality", MarketDataQuality)),
        _ck("ck_reference_observations_revision", "revision >= 1"),
        Index("ix_reference_observations_series_date", "series_id", "observation_date"),
    )

    series_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("reference_series.series_id"), primary_key=True
    )
    observation_date: Mapped[date] = mapped_column(Date, primary_key=True)
    provider_id: Mapped[str] = mapped_column(Text, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    value: Mapped[Decimal] = mapped_column(Numeric)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # NULL unless the source states when the value became available: never fabricated (M4.30)
    source_available_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    quality: Mapped[str] = mapped_column(Text)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, default=dict, server_default="{}"
    )


class ProviderRateEvent(Base):
    """M4.85 (CLOSEOUT 04-05, ADR-0083). One granted provider request, stamped with the DATABASE
    clock, so every process draws from the same window. Rows older than the window are deleted as
    the next request is granted, so the table stays as small as the budget."""

    __tablename__ = "provider_rate_events"
    __table_args__ = (
        _ck("ck_provider_rate_events_cost_positive", "cost > 0"),
        Index("ix_provider_rate_events_provider_at", "provider_id", "at"),
    )

    event_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    provider_id: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cost: Mapped[int] = mapped_column(Integer)


class ProviderRateBlock(Base):
    """M4.85: a 429 (or Retry-After) blocks EVERY caller of the provider until ``blocked_until``."""

    __tablename__ = "provider_rate_blocks"

    provider_id: Mapped[str] = mapped_column(Text, primary_key=True)
    blocked_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CorporateActionRow(Base):
    """M4.41 (CLOSEOUT 04-06, ADR-0085): what a provider says happened to a security, with the four
    times the spec keeps apart. ``provider_created_at`` is empty because Alpaca states none;
    ``first_seen_at`` is when THIS system first saw the action and never moves, ``ingested_at`` is
    when the current version was stored (a changed action bumps ``revision``). ``instrument_id`` is
    empty while the symbol is not in the instrument master: the row is kept, never dropped."""

    __tablename__ = "corporate_actions"
    __table_args__ = (
        _ck("ck_corporate_actions_type_valid", _in("action_type", CorporateActionType)),
        _ck("ck_corporate_actions_revision_positive", "revision >= 1"),
        Index("ix_corporate_actions_instrument_effective", "instrument_id", "effective_date"),
        Index("ix_corporate_actions_symbol", "symbol"),
    )

    provider_id: Mapped[str] = mapped_column(Text, primary_key=True)
    provider_action_id: Mapped[str] = mapped_column(Text, primary_key=True)
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("instruments.instrument_id"), default=None
    )
    action_type: Mapped[str] = mapped_column(Text)
    symbol: Mapped[str] = mapped_column(Text)
    cusip: Mapped[str | None] = mapped_column(Text, default=None)
    ex_date: Mapped[date | None] = mapped_column(Date, default=None)
    effective_date: Mapped[date | None] = mapped_column(Date, default=None)
    process_date: Mapped[date] = mapped_column(Date)
    record_date: Mapped[date | None] = mapped_column(Date, default=None)
    payable_date: Mapped[date | None] = mapped_column(Date, default=None)
    rate: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    old_rate: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    new_rate: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    cash_rate: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    content_hash: Mapped[str] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    provider_created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MarketDataRawArtifact(Base):
    """M4.54 / M4.62 (CLOSEOUT 04-08, ADR-0086): the manifest of raw provider answers kept under
    ``data/raw/market_data/``. ``pruned_at`` is set after the file was deleted; the row stays as the
    record that the answer existed, what it asked and what it hashed to."""

    __tablename__ = "market_data_raw_artifacts"
    __table_args__ = (
        _ck("ck_market_data_raw_artifacts_kind_valid", "kind IN ('REST_BARS')"),
        _ck(
            "ck_market_data_raw_artifacts_window",
            "window_start_ns IS NULL OR window_start_ns < window_end_ns",
        ),
        Index("uq_market_data_raw_artifacts_path", "relative_path", unique=True),
        Index("ix_market_data_raw_artifacts_live", "pruned_at", "created_at"),
    )

    artifact_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(Text)
    provider_id: Mapped[str] = mapped_column(Text)
    feed_id: Mapped[str] = mapped_column(Text)
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("instruments.instrument_id"), default=None
    )
    timeframe_seconds: Mapped[int | None] = mapped_column(Integer, default=None)
    window_start_ns: Mapped[int | None] = mapped_column(BigInteger, default=None)
    window_end_ns: Mapped[int | None] = mapped_column(BigInteger, default=None)
    relative_path: Mapped[str] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(String(64))
    raw_bytes: Mapped[int] = mapped_column(BigInteger)
    stored_bytes: Mapped[int] = mapped_column(BigInteger)
    request: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    http_status: Mapped[int | None] = mapped_column(Integer, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    pruned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
