"""Storing a filing's documents (M8.12, M8.85, M8.91): the original bytes first, then the text.

A document is identified by its bytes within a filing, so ingesting it again changes nothing. A
type this platform does not read (PDF, ZIP) is kept and marked UNPARSED; unsafe XML is kept and
marked REJECTED. Nothing is ever executed, rendered or followed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.fundamentals import documents
from trading_platform.fundamentals.domain.filings import sec_document_url
from trading_platform.fundamentals.ingestion import repository
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.fundamentals.models import (
    FilingChunkRow,
    FilingDocumentRow,
    RegulatoryFiling,
)
from trading_platform.fundamentals.sources.xml_safety import UnsafeXmlError, check_xml

DOCUMENT_PARSER_VERSION = "filing-document-1"
_NAMESPACE = uuid.UUID("0f6a9c32-5a0b-4b57-9a53-2f0f4a2d8b11")


@dataclass(frozen=True)
class DocumentResult:
    document_id: uuid.UUID
    parse_status: str
    chunks: int
    mime_mismatch: bool
    created: bool


class DocumentSource(Protocol):
    def get_filing_document(
        self, cik: int | str, accession_number: str, primary_document: str
    ) -> tuple[str, bytes]: ...


async def ingest_document(
    session: AsyncSession,
    store: RawArtifactStore,
    filing: RegulatoryFiling,
    content: bytes,
    *,
    filename: str,
    source_url: str,
    retrieved_at: datetime,
    declared_type: str | None = None,
    language: str | None = None,
) -> DocumentResult:
    """``filename`` is a label only: it never becomes a path (the store names files by hash)."""

    detected = documents.sniff_mime(content)
    documents.check_size(content, detected)
    artifact = store.put(
        content,
        source=filing.source,
        source_url=source_url,
        retrieved_at=retrieved_at,
        http_status=200,
        content_type=declared_type,
    )
    document_id = uuid.uuid5(_NAMESPACE, f"{filing.filing_id}|{artifact.sha256}")
    existing = await session.get(FilingDocumentRow, document_id)
    if existing is not None:
        count = await session.scalar(
            select(func.count())
            .select_from(FilingChunkRow)
            .where(FilingChunkRow.document_id == document_id)
        )
        return DocumentResult(
            document_id, existing.parse_status, count or 0, existing.mime_mismatch, False
        )
    await repository.record_artifact(session, artifact)

    status, chunks = "UNPARSED", []
    if detected == "text/html":
        status, chunks = "PARSED", documents.extract_html(content)
    elif detected == "text/plain":
        status, chunks = "PARSED", documents.extract_text(content)
    elif detected == "application/xml":
        try:
            check_xml(content)
        except UnsafeXmlError:
            status = "REJECTED"
    mismatch = documents.mime_mismatch(declared_type, detected)
    session.add(
        FilingDocumentRow(
            document_id=document_id,
            filing_id=filing.filing_id,
            raw_artifact_id=artifact.artifact_id,
            filename=filename[:200],
            source_url=source_url,
            declared_media_type=declared_type,
            detected_media_type=detected,
            mime_mismatch=mismatch,
            sha256=artifact.sha256,
            byte_length=artifact.byte_length,
            language=language,
            parse_status=status,
            retrieved_at=retrieved_at,
            parser_version=DOCUMENT_PARSER_VERSION,
        )
    )
    await session.flush()
    session.add_all(
        FilingChunkRow(
            chunk_id=uuid.uuid5(document_id, str(chunk.ordinal)),
            filing_id=filing.filing_id,
            document_id=document_id,
            ordinal=chunk.ordinal,
            section_path=chunk.section_path,
            locator=chunk.locator,
            text=chunk.text,
            sha256=chunk.sha256,
            cells=list(chunk.cells) or None,
            cell_values=list(chunk.values) or None,
        )
        for chunk in chunks
    )
    await session.flush()
    return DocumentResult(document_id, status, len(chunks), mismatch, True)


async def fetch_primary_document(
    session: AsyncSession,
    store: RawArtifactStore,
    source: DocumentSource,
    filing: RegulatoryFiling,
    *,
    cik: str,
    retrieved_at: datetime,
) -> DocumentResult:
    """The filing's primary document from the regulator's archive. The URL is built from the CIK,
    accession and a checked plain file name; a URL stored in metadata is never followed."""

    if not filing.primary_document:
        raise documents.DocumentRejectedError("the filing names no primary document")
    url = sec_document_url(cik, filing.source_filing_id, filing.primary_document)
    _, content = source.get_filing_document(cik, filing.source_filing_id, filing.primary_document)
    return await ingest_document(
        session,
        store,
        filing,
        content,
        filename=filing.primary_document,
        source_url=url,
        retrieved_at=retrieved_at,
    )


async def search_chunks(
    session: AsyncSession, filing_id: uuid.UUID, query: str, *, limit: int = 20
) -> list[FilingChunkRow]:
    """PostgreSQL full-text search over a filing's chunks (M8.84). ``simple``: no stemming, so
    Turkish and English are treated alike."""

    vector = func.to_tsvector("simple", FilingChunkRow.text)
    rows = await session.execute(
        select(FilingChunkRow)
        .where(
            FilingChunkRow.filing_id == filing_id,
            vector.op("@@")(func.plainto_tsquery("simple", query)),
        )
        .order_by(FilingChunkRow.document_id, FilingChunkRow.ordinal)
        .limit(limit)
    )
    return list(rows.scalars().all())
