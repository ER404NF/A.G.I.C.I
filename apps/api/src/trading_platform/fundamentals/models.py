"""M8 tables (M8.54-M8.56, M8.12): raw artifacts, regulatory filings, raw financial facts.

The spec's ``issuers`` / ``issuer_external_ids`` are the M3 ``issuers`` / ``issuer_identifiers``
(id_type ``SEC_CIK``), reused rather than duplicated. Money is ``numeric`` with no scale limit, so a
filing's reported precision is stored exactly (M8.17). ``raw_financial_facts.filing_id`` is nullable
on purpose: company-facts reports facts for filings whose metadata may not be ingested yet, so the
accession is stored on every fact and linked to ``regulatory_filings`` when that row exists.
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

_NOW = func.now()


class RawArtifactRow(Base):
    """One fetched payload (M8.12). The bytes live in the content-addressed store; this row is the
    record of that fetch."""

    __tablename__ = "raw_artifacts"
    __table_args__ = (
        CheckConstraint(
            "parser_status IN ('PENDING', 'PARSED', 'FAILED')",
            name="ck_raw_artifacts_parser_status_valid",
        ),
        CheckConstraint("byte_length >= 0", name="ck_raw_artifacts_length_nonnegative"),
        Index("ix_raw_artifacts_sha256", "sha256"),
        Index("ix_raw_artifacts_source_url", "source", "source_url"),
    )

    artifact_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    http_status: Mapped[int] = mapped_column(Integer)
    content_type: Mapped[str | None] = mapped_column(Text, default=None)
    sha256: Mapped[str] = mapped_column(Text)
    byte_length: Mapped[int] = mapped_column(BigInteger)
    storage_path: Mapped[str] = mapped_column(Text)
    parser_status: Mapped[str] = mapped_column(Text, default="PENDING", server_default="PENDING")
    parser_version: Mapped[str | None] = mapped_column(Text, default=None)
    parser_error: Mapped[str | None] = mapped_column(Text, default=None)


class RegulatoryFiling(Base):
    """M8.55. Filing date, acceptance time and report period end are three columns, never one."""

    __tablename__ = "regulatory_filings"
    __table_args__ = (
        UniqueConstraint("source", "source_filing_id", name="uq_regulatory_filings_source_id"),
        Index("ix_regulatory_filings_issuer_filed", "issuer_id", "filed_date"),
        Index("ix_regulatory_filings_issuer_accepted", "issuer_id", "accepted_at"),
    )

    filing_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    issuer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("issuers.issuer_id"))
    source: Mapped[str] = mapped_column(Text)
    source_filing_id: Mapped[str] = mapped_column(Text)  # the dashed accession for SEC
    form_type: Mapped[str] = mapped_column(Text)
    filing_type: Mapped[str | None] = mapped_column(Text, default=None)
    filed_date: Mapped[date] = mapped_column(Date)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    first_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    report_period_start: Mapped[date | None] = mapped_column(Date, default=None)
    report_period_end: Mapped[date | None] = mapped_column(Date, default=None)
    fiscal_year: Mapped[int | None] = mapped_column(Integer, default=None)
    fiscal_period: Mapped[str | None] = mapped_column(Text, default=None)
    consolidation_scope: Mapped[str | None] = mapped_column(Text, default=None)
    primary_document: Mapped[str | None] = mapped_column(Text, default=None)
    primary_document_url: Mapped[str | None] = mapped_column(Text, default=None)
    items: Mapped[str | None] = mapped_column(Text, default=None)
    is_xbrl: Mapped[bool | None] = mapped_column(Boolean, default=None)
    is_inline_xbrl: Mapped[bool | None] = mapped_column(Boolean, default=None)
    raw_artifact_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("raw_artifacts.artifact_id"), default=None
    )
    amendment_of: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("regulatory_filings.filing_id"), default=None
    )
    parser_version: Mapped[str | None] = mapped_column(Text, default=None)
    parse_status: Mapped[str | None] = mapped_column(Text, default=None)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class RawFinancialFactRow(Base):
    """M8.16: a fact exactly as the source reported it. No normalization happens in this table."""

    __tablename__ = "raw_financial_facts"
    __table_args__ = (
        CheckConstraint(
            "(value_decimal IS NOT NULL) <> (value_text IS NOT NULL)",
            name="ck_raw_financial_facts_one_value",
        ),
        Index("ix_raw_financial_facts_issuer_concept", "issuer_id", "taxonomy", "concept"),
        Index("ix_raw_financial_facts_filing", "filing_id"),
        Index("ix_raw_financial_facts_accession", "accession"),
    )

    source_fact_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    issuer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("issuers.issuer_id"))
    filing_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("regulatory_filings.filing_id"), default=None
    )
    accession: Mapped[str] = mapped_column(Text)
    raw_artifact_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("raw_artifacts.artifact_id"), default=None
    )
    taxonomy: Mapped[str] = mapped_column(Text)
    concept: Mapped[str] = mapped_column(Text)
    label: Mapped[str | None] = mapped_column(Text, default=None)
    value_decimal: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    value_text: Mapped[str | None] = mapped_column(Text, default=None)
    unit: Mapped[str] = mapped_column(Text)
    start_date: Mapped[date | None] = mapped_column(Date, default=None)
    end_date: Mapped[date | None] = mapped_column(Date, default=None)
    instant_date: Mapped[date | None] = mapped_column(Date, default=None)
    dimensions: Mapped[dict[str, Any]] = mapped_column(JSONB)
    decimals: Mapped[int | None] = mapped_column(Integer, default=None)
    context_id: Mapped[str | None] = mapped_column(Text, default=None)
    is_custom_concept: Mapped[bool] = mapped_column(Boolean, default=False)
    source_locator: Mapped[str | None] = mapped_column(Text, default=None)
    form: Mapped[str | None] = mapped_column(Text, default=None)
    filed_date: Mapped[date | None] = mapped_column(Date, default=None)
    fiscal_year: Mapped[int | None] = mapped_column(Integer, default=None)
    fiscal_period: Mapped[str | None] = mapped_column(Text, default=None)
    frame: Mapped[str | None] = mapped_column(Text, default=None)
    taxonomy_version: Mapped[str | None] = mapped_column(Text, default=None)


class NormalizedFinancialFactRow(Base):
    """M8.56. The canonical value of a raw fact under one mapping version. ``knowledge_start`` is
    when it could first be known; ``knowledge_end`` is set only when a later filing REPLACED the
    value (status SUPERSEDED) and never deletes anything."""

    __tablename__ = "normalized_financial_facts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('NORMALIZED', 'AMBIGUOUS', 'DERIVED', 'SUPERSEDED')",
            name="ck_normalized_financial_facts_status_valid",
        ),
        CheckConstraint(
            "value_origin IN ('REPORTED', 'DERIVED')",
            name="ck_normalized_financial_facts_origin_valid",
        ),
        CheckConstraint(
            "(status = 'AMBIGUOUS') = (value IS NULL)",
            name="ck_normalized_financial_facts_value_iff_resolved",
        ),
        Index(
            "ix_normalized_financial_facts_lookup",
            "issuer_id",
            "canonical_metric",
            "period_end",
            "knowledge_start",
        ),
        Index("ix_normalized_financial_facts_filing", "filing_id"),
    )

    normalized_fact_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    issuer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("issuers.issuer_id"))
    filing_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("regulatory_filings.filing_id"))
    canonical_metric: Mapped[str] = mapped_column(Text)
    value: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    unit: Mapped[str] = mapped_column(Text)
    period_start: Mapped[date | None] = mapped_column(Date, default=None)
    period_end: Mapped[date | None] = mapped_column(Date, default=None)
    instant_date: Mapped[date | None] = mapped_column(Date, default=None)
    period_semantics: Mapped[str] = mapped_column(Text)
    filing_fiscal_year: Mapped[int | None] = mapped_column(Integer, default=None)
    filing_fiscal_period: Mapped[str | None] = mapped_column(Text, default=None)
    value_origin: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    flags: Mapped[list[str]] = mapped_column(JSONB)
    formula: Mapped[str | None] = mapped_column(Text, default=None)
    source_fact_ids: Mapped[list[str]] = mapped_column(JSONB)
    mapping_version: Mapped[str] = mapped_column(Text)
    parser_version: Mapped[str] = mapped_column(Text)
    knowledge_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    knowledge_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class NormalizationRunRow(Base):
    """One execution of the normalizer for one issuer, with what it did and did not do."""

    __tablename__ = "normalization_runs"
    __table_args__ = (Index("ix_normalization_runs_issuer", "issuer_id", "started_at"),)

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    issuer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("issuers.issuer_id"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    mapping_version: Mapped[str] = mapped_column(Text)
    parser_version: Mapped[str] = mapped_column(Text)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB)


class CompanyEventRow(Base):
    """M8.52: one thing that happened to an issuer, from any source. SEC filings create the first
    ones (M8.32) and M9 news reuses the table. Dates that mean different things stay in different
    places (M8.53): ``occurred_at`` is the announcement, ``observed_at`` is when WE first saw it,
    ``effective_date`` is what the event is about (a report period end), and anything event-specific
    lives in ``payload``. ``observed_at`` and ``created_at`` never change after the first write."""

    __tablename__ = "company_events"
    __table_args__ = (
        UniqueConstraint("source", "source_event_id", name="uq_company_events_source_event"),
        Index("ix_company_events_issuer_occurred", "issuer_id", "occurred_at"),
        Index("ix_company_events_instrument_occurred", "instrument_id", "occurred_at"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("instruments.instrument_id"), default=None
    )
    issuer_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("issuers.issuer_id"))
    source: Mapped[str] = mapped_column(Text)
    source_event_id: Mapped[str] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(Text)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    effective_date: Mapped[date | None] = mapped_column(Date, default=None)
    title: Mapped[str | None] = mapped_column(Text, default=None)
    summary: Mapped[str | None] = mapped_column(Text, default=None)
    source_url: Mapped[str] = mapped_column(Text)
    raw_artifact_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("raw_artifacts.artifact_id"), default=None
    )
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    parser_version: Mapped[str | None] = mapped_column(Text, default=None)
    supersedes_event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("company_events.event_id"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW)


class FilingDocumentRow(Base):
    """One document of a filing (M8.49, M8.85): the original bytes are the raw artifact."""

    __tablename__ = "filing_documents"
    __table_args__ = (
        UniqueConstraint("filing_id", "sha256", name="uq_filing_documents_filing_sha256"),
        CheckConstraint(
            "parse_status IN ('PARSED', 'UNPARSED', 'REJECTED')",
            name="ck_filing_documents_parse_status_valid",
        ),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    filing_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("regulatory_filings.filing_id"))
    raw_artifact_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("raw_artifacts.artifact_id")
    )
    filename: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(Text)
    declared_media_type: Mapped[str | None] = mapped_column(Text, default=None)
    detected_media_type: Mapped[str] = mapped_column(Text)
    mime_mismatch: Mapped[bool] = mapped_column(Boolean, default=False)
    sha256: Mapped[str] = mapped_column(Text)
    byte_length: Mapped[int] = mapped_column(BigInteger)
    language: Mapped[str | None] = mapped_column(Text, default=None)
    parse_status: Mapped[str] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    parser_version: Mapped[str] = mapped_column(Text)


class FilingChunkRow(Base):
    """M8.85-M8.87: a structural piece of a document's text, citable to document and filing."""

    __tablename__ = "filing_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "ordinal", name="uq_filing_chunks_document_ordinal"),
        Index("ix_filing_chunks_filing", "filing_id"),
        Index(
            "ix_filing_chunks_search",
            text("to_tsvector('simple'::regconfig, text)"),
            postgresql_using="gin",
        ),
    )

    chunk_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    filing_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("regulatory_filings.filing_id"))
    document_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("filing_documents.document_id"))
    ordinal: Mapped[int] = mapped_column(Integer)
    section_path: Mapped[str] = mapped_column(Text)
    locator: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(Text)
    cells: Mapped[list[str] | None] = mapped_column(JSONB, default=None)
    cell_values: Mapped[list[str | None] | None] = mapped_column(JSONB, default=None)


class FinancialStatementRow(Base):
    """M8.36: one statement of one filing for one period, under one mapping version."""

    __tablename__ = "financial_statements"
    __table_args__ = (
        CheckConstraint(
            "statement_type IN ('BALANCE_SHEET', 'INCOME', 'CASH_FLOW', 'EQUITY')",
            name="ck_financial_statements_type_valid",
        ),
        Index("ix_financial_statements_filing", "filing_id"),
    )

    statement_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    filing_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("regulatory_filings.filing_id"))
    statement_type: Mapped[str] = mapped_column(Text)
    period_start: Mapped[date | None] = mapped_column(Date, default=None)
    period_end: Mapped[date] = mapped_column(Date)
    currency: Mapped[str | None] = mapped_column(Text, default=None)
    consolidation_scope: Mapped[str | None] = mapped_column(Text, default=None)
    source_language: Mapped[str | None] = mapped_column(Text, default=None)
    mapping_version: Mapped[str] = mapped_column(Text)


class StatementLineRow(Base):
    __tablename__ = "statement_lines"

    statement_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("financial_statements.statement_id", ondelete="CASCADE"),
        primary_key=True,
    )
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    canonical_metric: Mapped[str | None] = mapped_column(Text, default=None)
    source_concept: Mapped[str] = mapped_column(Text)
    source_label: Mapped[str | None] = mapped_column(Text, default=None)
    value: Mapped[Decimal | None] = mapped_column(Numeric, default=None)
    unit: Mapped[str] = mapped_column(Text)
    fact_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("raw_financial_facts.source_fact_id")
    )
