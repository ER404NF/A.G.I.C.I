"""KAP disclosures into filings, documents and the company timeline (M8.42-M8.53, M8.73).

The order is the one used for SEC: the bytes as received are stored first, then parsed, so a
contract change keeps the evidence and fails loudly. Ingesting a disclosure again changes nothing.
A correction is a new disclosure that names the earlier one; both are kept. Only the exact
disclosure is read: there is no item-search source here, so delayed summary data can never
overwrite a report (M8.45).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.data_sources.providers.mkk.models import DisclosureDetail, DisclosureInfo
from trading_platform.fundamentals.events import event_id_for
from trading_platform.fundamentals.ingestion import repository
from trading_platform.fundamentals.ingestion.documents import ingest_document
from trading_platform.fundamentals.ingestion.raw_store import ParserStatus, RawArtifactStore
from trading_platform.fundamentals.models import CompanyEventRow, RegulatoryFiling
from trading_platform.fundamentals.sources.kap.parser import (
    KAP_PARSER_VERSION,
    KapContractError,
    KapDisclosure,
    parse_disclosure,
)
from trading_platform.instruments.enums import IssuerIdentifierType
from trading_platform.instruments.models import Issuer, IssuerIdentifier
from trading_platform.instruments.normalization import GenericNameNormalizer

KAP = "KAP"
KAP_SOURCE_ID = "mkk_vyk"
_FILING_NAMESPACE = uuid.UUID("8a1f4a2e-9d33-4c55-9a9b-1f6f0f2c7d10")
_NAMES = GenericNameNormalizer()


class KapSourceAdapter(Protocol):
    """M8.42: what ingestion needs. ``MkkRestClient`` is one; domain code knows no endpoint."""

    def disclosures(self, disclosure_index: str) -> list[DisclosureInfo]: ...

    def disclosure_detail_raw(
        self, disclosure_index: str, *, file_type: str = "data"
    ) -> tuple[bytes, DisclosureDetail]: ...

    def download_attachment(self, attachment_id: str) -> bytes: ...


@dataclass(frozen=True)
class KapIngestResult:
    filing_id: uuid.UUID
    created: bool
    documents: int
    skipped_attachments: int


async def ensure_kap_issuer(session: AsyncSession, member_id: str, name: str) -> uuid.UUID:
    """The KAP member id is the identity (M8.40); a ticker is never used for it."""

    found = await session.scalar(
        select(IssuerIdentifier.issuer_id).where(
            IssuerIdentifier.id_type == IssuerIdentifierType.KAP_MEMBER_ID.value,
            IssuerIdentifier.id_value == member_id,
        )
    )
    if found is not None:
        return found
    issuer = Issuer(
        legal_name=name, normalized_name=_NAMES.normalize_for_match(name), country_code="TR"
    )
    session.add(issuer)
    await session.flush()
    session.add(
        IssuerIdentifier(
            issuer_id=issuer.issuer_id,
            id_type=IssuerIdentifierType.KAP_MEMBER_ID.value,
            id_value=member_id,
            source_id=KAP_SOURCE_ID,
        )
    )
    await session.flush()
    return issuer.issuer_id


async def _filing_by_id(session: AsyncSession, disclosure_id: str) -> RegulatoryFiling | None:
    return await session.scalar(
        select(RegulatoryFiling).where(
            RegulatoryFiling.source == KAP,
            RegulatoryFiling.source_filing_id == disclosure_id,
        )
    )


def _event_payload(item: KapDisclosure) -> dict[str, object]:
    return {
        "stock_codes": list(item.stock_codes),
        "disclosure_type": item.disclosure_type,
        "disclosure_class": item.disclosure_class,
        "languages": list(item.languages),
        "subject": item.subject,
        "summary": item.summary,
        "consolidation": item.consolidation_scope,
        "consolidation_source_label": item.consolidation_label,
        "year": item.year,
        "period_source_label": item.period_label,
        "period_semantics": item.period_semantics,
        "related_disclosure_id": item.related_disclosure_id,
        "attachments": [a.filename for a in item.attachments],
    }


async def ingest_disclosure(
    session: AsyncSession,
    store: RawArtifactStore,
    adapter: KapSourceAdapter,
    disclosure_id: str,
    *,
    retrieved_at: datetime,
) -> KapIngestResult:
    content, detail = adapter.disclosure_detail_raw(disclosure_id)
    artifact = store.put(
        content,
        source=KAP,
        source_url=f"mkk:disclosureDetail/{disclosure_id}",
        retrieved_at=retrieved_at,
        http_status=200,
        content_type="application/json",
    )
    await repository.record_artifact(session, artifact)
    try:
        item = parse_disclosure(detail)
        if item.disclosure_id != disclosure_id:
            raise KapContractError("the answer is for another disclosure")
    except KapContractError as exc:
        await repository.mark_artifact(
            session,
            artifact.artifact_id,
            ParserStatus.FAILED,
            parser_version=KAP_PARSER_VERSION,
            error=str(exc),
        )
        raise
    await repository.mark_artifact(
        session, artifact.artifact_id, ParserStatus.PARSED, parser_version=KAP_PARSER_VERSION
    )

    filing = await _filing_by_id(session, item.disclosure_id)
    created = filing is None
    if filing is None:
        issuer_id = await ensure_kap_issuer(session, item.member_id, item.company_name)
        original = (
            await _filing_by_id(session, item.related_disclosure_id)
            if item.related_disclosure_id
            else None
        )
        filing = RegulatoryFiling(
            filing_id=uuid.uuid5(_FILING_NAMESPACE, item.disclosure_id),
            issuer_id=issuer_id,
            source=KAP,
            source_filing_id=item.disclosure_id,
            form_type=(item.disclosure_type or item.disclosure_class or "OTHER")[:40],
            filing_type=item.period_semantics,
            filed_date=item.published_at.date(),
            accepted_at=item.published_at,
            first_observed_at=retrieved_at,
            fiscal_year=item.year,
            fiscal_period=item.period_label,
            consolidation_scope=item.consolidation_scope,
            primary_document_url=item.source_url,
            raw_artifact_id=artifact.artifact_id,
            amendment_of=None
            if original is None or original.issuer_id != issuer_id
            else original.filing_id,
            parser_version=KAP_PARSER_VERSION,
            parse_status="PARSED",
        )
        session.add(filing)
        await session.flush()
        title = item.subject.get("tr") or item.subject.get("en")
        session.add(
            CompanyEventRow(
                event_id=event_id_for(KAP, item.disclosure_id),
                instrument_id=None,
                issuer_id=issuer_id,
                source=KAP,
                source_event_id=item.disclosure_id,
                event_type=item.event_type,
                occurred_at=item.published_at,
                observed_at=retrieved_at,
                effective_date=None,  # the contract states no effective date
                title=None if title is None else title[:500],
                summary=item.summary.get("tr") or item.summary.get("en"),
                source_url=item.source_url,
                raw_artifact_id=artifact.artifact_id,
                payload=_event_payload(item),
                parser_version=KAP_PARSER_VERSION,
            )
        )
        await session.flush()

    documents = skipped = 0
    for language, body in item.messages.items():
        await ingest_document(
            session,
            store,
            filing,
            f"<html><body>{body}</body></html>".encode(),
            filename=f"disclosure-{language}.html",
            source_url=item.source_url,
            retrieved_at=retrieved_at,
            declared_type="text/html",
            language=language,
        )
        documents += 1
    for attachment in item.attachments:
        if attachment.attachment_id is None:
            skipped += 1  # not the API's own download path: recorded on the event, never fetched
            continue
        await ingest_document(
            session,
            store,
            filing,
            adapter.download_attachment(attachment.attachment_id),
            filename=attachment.filename,
            source_url=attachment.source_url,
            retrieved_at=retrieved_at,
        )
        documents += 1
    return KapIngestResult(filing.filing_id, created, documents, skipped)


async def ingest_from(
    session: AsyncSession,
    store: RawArtifactStore,
    adapter: KapSourceAdapter,
    start_index: str,
    *,
    retrieved_at: datetime,
) -> list[KapIngestResult]:
    """M8.73: the disclosures from ``start_index`` on (the API returns at most 50 per call).
    Already stored ones are not fetched again."""

    results: list[KapIngestResult] = []
    for info in adapter.disclosures(start_index):
        index = info.disclosureIndex
        if not index or await _filing_by_id(session, index) is not None:
            continue
        results.append(
            await ingest_disclosure(session, store, adapter, index, retrieved_at=retrieved_at)
        )
    return results
