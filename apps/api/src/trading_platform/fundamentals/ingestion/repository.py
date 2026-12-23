"""Idempotent persistence for M8 ingestion (M8.70).

Keys: SEC filing = accession, raw artifact = its deterministic id, raw fact = its deterministic
source fact id. Re-running an ingestion job never duplicates a row. Filing metadata the regulator
later corrects IS updated (and counted), but ``first_observed_at`` never moves: it is when THIS
system first saw the filing, which is the only honest anti-lookahead clock for our own data.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.fundamentals.domain.facts import RawFinancialFact
from trading_platform.fundamentals.domain.filings import (
    FilingIdentityError,
    FilingRecord,
    base_form,
    is_amendment_form,
)
from trading_platform.fundamentals.ingestion.raw_store import ParserStatus, RawArtifact
from trading_platform.fundamentals.models import (
    RawArtifactRow,
    RawFinancialFactRow,
    RegulatoryFiling,
)
from trading_platform.instruments.enums import IssuerIdentifierType
from trading_platform.instruments.models import Issuer, IssuerIdentifier
from trading_platform.instruments.normalization import GenericNameNormalizer

SEC = "SEC"
SEC_EDGAR_SOURCE_ID = "sec_edgar_submissions"
FACT_BATCH = 500  # 24 columns x 500 rows stays well under PostgreSQL's parameter limit

_NAMES = GenericNameNormalizer()

_FILING_FIELDS = (
    "form_type",
    "filed_date",
    "accepted_at",
    "report_period_end",
    "primary_document",
    "primary_document_url",
    "items",
    "is_xbrl",
    "is_inline_xbrl",
)


@dataclass(frozen=True)
class FilingUpsertResult:
    inserted: int
    updated: int
    unchanged: int


async def find_sec_issuer(session: AsyncSession, cik: str) -> uuid.UUID | None:
    """The issuer already registered for a CIK, or None. Never creates one."""

    return (
        (
            await session.execute(
                select(IssuerIdentifier.issuer_id).where(
                    IssuerIdentifier.id_type == IssuerIdentifierType.SEC_CIK.value,
                    IssuerIdentifier.id_value == cik,
                )
            )
        )
        .scalars()
        .first()
    )


async def ensure_sec_issuer(session: AsyncSession, cik: str, legal_name: str) -> uuid.UUID:
    """The issuer for a CIK, created once. The CIK is the permanent identity (M8.3); a ticker is
    never used for this. An issuer the M3 enrichment already created is reused, not duplicated."""

    existing = await find_sec_issuer(session, cik)
    if existing is not None:
        return existing
    issuer = Issuer(
        legal_name=legal_name,
        normalized_name=_NAMES.normalize_for_match(legal_name),
        country_code="US",
    )
    session.add(issuer)
    await session.flush()
    session.add(
        IssuerIdentifier(
            issuer_id=issuer.issuer_id,
            id_type=IssuerIdentifierType.SEC_CIK.value,
            id_value=cik,
            source_id=SEC_EDGAR_SOURCE_ID,
        )
    )
    await session.flush()
    return issuer.issuer_id


async def record_artifact(session: AsyncSession, artifact: RawArtifact) -> None:
    """Idempotent: the same fetch (same bytes, URL and retrieval time) is one row."""

    await session.execute(
        insert(RawArtifactRow)
        .values(
            artifact_id=artifact.artifact_id,
            source=artifact.source,
            source_url=artifact.source_url,
            retrieved_at=artifact.retrieved_at,
            http_status=artifact.http_status,
            content_type=artifact.content_type,
            sha256=artifact.sha256,
            byte_length=artifact.byte_length,
            storage_path=artifact.storage_path,
            parser_status=artifact.parser_status.value,
        )
        .on_conflict_do_nothing(index_elements=["artifact_id"])
    )


async def mark_artifact(
    session: AsyncSession,
    artifact_id: uuid.UUID,
    status: ParserStatus,
    *,
    parser_version: str,
    error: str | None = None,
) -> None:
    row = await session.get(RawArtifactRow, artifact_id)
    if row is None:
        raise LookupError(f"no raw artifact {artifact_id}")
    row.parser_status = status.value
    row.parser_version = parser_version
    row.parser_error = None if error is None else error[:2000]


def _filing_values(record: FilingRecord) -> dict[str, object]:
    try:
        document_url = record.primary_document_url()
    except FilingIdentityError:
        if record.in_v1_scope:
            raise
        # Some ownership forms name a nested stylesheet path. Keep the filing and the raw name:
        # one of them must not stop the 10-K beside it from being stored.
        document_url = None
    return {
        "form_type": record.form_type,
        "filed_date": record.filed_date,
        "accepted_at": record.accepted_at,
        "report_period_end": record.report_period_end,
        "primary_document": record.primary_document,
        "primary_document_url": document_url,
        "items": record.items,
        "is_xbrl": record.is_xbrl,
        "is_inline_xbrl": record.is_inline_xbrl,
    }


async def upsert_filings(
    session: AsyncSession,
    issuer_id: uuid.UUID,
    records: Sequence[FilingRecord],
    *,
    observed_at: datetime,
    raw_artifact_id: uuid.UUID | None,
    parser_version: str,
) -> FilingUpsertResult:
    accessions = [r.accession.dashed for r in records]
    existing = {
        row.source_filing_id: row
        for row in (
            await session.execute(
                select(RegulatoryFiling).where(
                    RegulatoryFiling.source == SEC,
                    RegulatoryFiling.source_filing_id.in_(accessions),
                )
            )
        ).scalars()
    }
    inserted = updated = unchanged = 0
    for record in records:
        values = _filing_values(record)
        row = existing.get(record.accession.dashed)
        if row is None:
            session.add(
                RegulatoryFiling(
                    issuer_id=issuer_id,
                    source=SEC,
                    source_filing_id=record.accession.dashed,
                    first_observed_at=observed_at,
                    raw_artifact_id=raw_artifact_id,
                    parser_version=parser_version,
                    parse_status="PARSED",
                    **values,
                )
            )
            inserted += 1
            continue
        if row.issuer_id != issuer_id:
            # an accession belongs to exactly one filer; a mismatch is a data error, not an update
            raise ValueError(
                f"accession {record.accession.dashed} is already recorded for another issuer"
            )
        changed = [name for name in _FILING_FIELDS if getattr(row, name) != values[name]]
        if changed:
            for name in changed:
                setattr(row, name, values[name])
            row.raw_artifact_id = raw_artifact_id
            row.parser_version = parser_version
            updated += 1
        else:
            unchanged += 1
    await session.flush()
    await link_amendments(session, issuer_id)
    return FilingUpsertResult(inserted, updated, unchanged)


async def insert_raw_facts(
    session: AsyncSession,
    issuer_id: uuid.UUID,
    facts: Iterable[RawFinancialFact],
    *,
    raw_artifact_id: uuid.UUID | None,
) -> int:
    """Insert facts that are not already stored; returns how many were new. Facts are never
    updated: a raw fact is immutable, a corrected value arrives as a new fact from a new filing."""

    filing_ids = {
        row.source_filing_id: row.filing_id
        for row in (
            await session.execute(
                select(RegulatoryFiling.source_filing_id, RegulatoryFiling.filing_id).where(
                    RegulatoryFiling.issuer_id == issuer_id, RegulatoryFiling.source == SEC
                )
            )
        ).all()
    }
    inserted = 0
    batch: list[dict[str, object]] = []

    async def flush() -> None:
        nonlocal inserted
        if not batch:
            return
        result = await session.execute(
            insert(RawFinancialFactRow)
            .values(batch)
            .on_conflict_do_nothing(index_elements=["source_fact_id"])
            .returning(RawFinancialFactRow.source_fact_id)
        )
        inserted += len(result.all())
        batch.clear()

    for fact in facts:
        batch.append(
            {
                "source_fact_id": fact.source_fact_id,
                "issuer_id": issuer_id,
                "filing_id": filing_ids.get(fact.accession),
                "accession": fact.accession,
                "raw_artifact_id": raw_artifact_id,
                "taxonomy": fact.taxonomy,
                "concept": fact.concept,
                "label": fact.label,
                "value_decimal": fact.value_decimal,
                "value_text": fact.value_text,
                "unit": fact.unit,
                "start_date": fact.start_date,
                "end_date": fact.end_date,
                "instant_date": fact.instant_date,
                "dimensions": fact.dimensions,
                "decimals": fact.decimals,
                "context_id": fact.context_id,
                "is_custom_concept": fact.is_custom_concept,
                "source_locator": fact.source_locator,
                "form": fact.form,
                "filed_date": fact.filed_date,
                "fiscal_year": fact.fiscal_year,
                "fiscal_period": fact.fiscal_period,
                "frame": fact.frame,
                "taxonomy_version": fact.taxonomy_version,
            }
        )
        if len(batch) >= FACT_BATCH:
            await flush()
    await flush()
    return inserted


async def link_facts_to_filings(session: AsyncSession, issuer_id: uuid.UUID) -> int:
    """Attach facts that arrived before their filing's metadata. Returns how many were linked."""

    filings = {
        row.source_filing_id: row.filing_id
        for row in (
            await session.execute(
                select(RegulatoryFiling.source_filing_id, RegulatoryFiling.filing_id).where(
                    RegulatoryFiling.issuer_id == issuer_id, RegulatoryFiling.source == SEC
                )
            )
        ).all()
    }
    orphans = (
        (
            await session.execute(
                select(RawFinancialFactRow).where(
                    RawFinancialFactRow.issuer_id == issuer_id,
                    RawFinancialFactRow.filing_id.is_(None),
                    RawFinancialFactRow.accession.in_(list(filings)),
                )
            )
        )
        .scalars()
        .all()
    )
    for fact in orphans:
        fact.filing_id = filings[fact.accession]
    await session.flush()
    return len(orphans)


async def link_amendments(session: AsyncSession, issuer_id: uuid.UUID) -> int:
    """Point every amendment at the original it restates (M8.29): the newest earlier filing of the
    same issuer, source, base form and report period that is not itself an amendment. An amendment
    whose original is not stored, or is ambiguous by missing period, stays unlinked."""

    rows = (
        (
            await session.execute(
                select(RegulatoryFiling)
                .where(RegulatoryFiling.issuer_id == issuer_id)
                .order_by(RegulatoryFiling.filed_date, RegulatoryFiling.accepted_at)
            )
        )
        .scalars()
        .all()
    )
    linked = 0
    originals: dict[tuple[str, str, date], uuid.UUID] = {}
    for row in rows:
        if row.report_period_end is None:
            continue
        key = (row.source, base_form(row.form_type), row.report_period_end)
        if not is_amendment_form(row.form_type):
            originals[key] = row.filing_id
        elif row.amendment_of is None and key in originals:
            row.amendment_of = originals[key]
            linked += 1
    await session.flush()
    return linked
