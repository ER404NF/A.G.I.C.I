"""The two SEC ingestion flows (M8.98 steps 3-11): store the raw bytes FIRST, then parse them.

Neither function fetches: the caller hands over bytes the M0 SEC client (or a bulk file, or a test
fixture) already retrieved. That keeps parsing and persistence deterministic and offline. If parsing
fails the raw artifact stays stored and is marked FAILED, so a parser fix can reprocess it without
contacting the regulator again (M8.12, M8.77).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.fundamentals.domain.filings import normalize_cik
from trading_platform.fundamentals.events import sync_filing_events
from trading_platform.fundamentals.ingestion import repository
from trading_platform.fundamentals.ingestion.raw_store import ParserStatus, RawArtifactStore
from trading_platform.fundamentals.sources.sec.companyfacts import (
    CompanyFactsParseError,
    parse_companyfacts,
)
from trading_platform.fundamentals.sources.sec.submissions import (
    SubmissionsParseError,
    parse_history_shard,
    parse_submissions,
)

SUBMISSIONS_PARSER_VERSION = "sec-submissions-1"
COMPANYFACTS_PARSER_VERSION = "sec-companyfacts-1"


class IngestionFailedError(Exception):
    """The payload was stored but could not be parsed."""


@dataclass(frozen=True)
class SubmissionsIngestResult:
    issuer_id: object
    cik: str
    inserted: int
    updated: int
    unchanged: int
    shard_urls: tuple[str, ...]  # older history the caller may fetch next


@dataclass(frozen=True)
class ShardIngestResult:
    cik: str
    inserted: int
    updated: int
    unchanged: int


@dataclass(frozen=True)
class CompanyFactsIngestResult:
    cik: str
    facts_seen: int
    facts_inserted: int
    facts_linked: int


async def ingest_submissions(
    session: AsyncSession,
    store: RawArtifactStore,
    *,
    content: bytes,
    source_url: str,
    retrieved_at: datetime,
    http_status: int = 200,
) -> SubmissionsIngestResult:
    artifact = store.put(
        content,
        source=repository.SEC,
        source_url=source_url,
        retrieved_at=retrieved_at,
        http_status=http_status,
        content_type="application/json",
    )
    await repository.record_artifact(session, artifact)
    try:
        snapshot = parse_submissions(content)
    except SubmissionsParseError as exc:
        await repository.mark_artifact(
            session,
            artifact.artifact_id,
            ParserStatus.FAILED,
            parser_version=SUBMISSIONS_PARSER_VERSION,
            error=str(exc),
        )
        raise IngestionFailedError(str(exc)) from exc

    issuer_id = await repository.ensure_sec_issuer(session, snapshot.cik, snapshot.name)
    result = await repository.upsert_filings(
        session,
        issuer_id,
        snapshot.filings,
        observed_at=retrieved_at,
        raw_artifact_id=artifact.artifact_id,
        parser_version=SUBMISSIONS_PARSER_VERSION,
    )
    await sync_filing_events(session, issuer_id)  # every filing is also a timeline event (M8.32)
    await repository.link_facts_to_filings(session, issuer_id)
    await repository.mark_artifact(
        session,
        artifact.artifact_id,
        ParserStatus.PARSED,
        parser_version=SUBMISSIONS_PARSER_VERSION,
    )
    return SubmissionsIngestResult(
        issuer_id=issuer_id,
        cik=snapshot.cik,
        inserted=result.inserted,
        updated=result.updated,
        unchanged=result.unchanged,
        shard_urls=tuple(shard.url for shard in snapshot.shards),
    )


async def ingest_history_shard(
    session: AsyncSession,
    store: RawArtifactStore,
    *,
    content: bytes,
    cik: str,
    source_url: str,
    retrieved_at: datetime,
    http_status: int = 200,
) -> ShardIngestResult:
    """An additional history file of a CIK the main submissions file pointed at (M8.4).

    The issuer must already exist: a shard carries no company name and the CIK is the identity, so
    importing one before the issuer's own submissions would have to invent a name. The same rules
    as the main file apply: raw bytes first, a parse failure keeps them and marks FAILED.
    """

    cik = normalize_cik(cik)
    issuer_id = await repository.find_sec_issuer(session, cik)
    if issuer_id is None:
        raise IngestionFailedError(
            f"no issuer is registered for CIK {cik}: import its submissions file first"
        )
    artifact = store.put(
        content,
        source=repository.SEC,
        source_url=source_url,
        retrieved_at=retrieved_at,
        http_status=http_status,
        content_type="application/json",
    )
    await repository.record_artifact(session, artifact)
    try:
        records = parse_history_shard(content, cik=cik)
    except SubmissionsParseError as exc:
        await repository.mark_artifact(
            session,
            artifact.artifact_id,
            ParserStatus.FAILED,
            parser_version=SUBMISSIONS_PARSER_VERSION,
            error=str(exc),
        )
        raise IngestionFailedError(str(exc)) from exc
    result = await repository.upsert_filings(
        session,
        issuer_id,
        records,
        observed_at=retrieved_at,
        raw_artifact_id=artifact.artifact_id,
        parser_version=SUBMISSIONS_PARSER_VERSION,
    )
    await sync_filing_events(session, issuer_id)  # every filing is also a timeline event (M8.32)
    await repository.link_facts_to_filings(session, issuer_id)
    await repository.mark_artifact(
        session,
        artifact.artifact_id,
        ParserStatus.PARSED,
        parser_version=SUBMISSIONS_PARSER_VERSION,
    )
    return ShardIngestResult(
        cik=cik, inserted=result.inserted, updated=result.updated, unchanged=result.unchanged
    )


async def ingest_companyfacts(
    session: AsyncSession,
    store: RawArtifactStore,
    *,
    content: bytes,
    source_url: str,
    retrieved_at: datetime,
    issuer_name: str,
    http_status: int = 200,
) -> CompanyFactsIngestResult:
    artifact = store.put(
        content,
        source=repository.SEC,
        source_url=source_url,
        retrieved_at=retrieved_at,
        http_status=http_status,
        content_type="application/json",
    )
    await repository.record_artifact(session, artifact)
    try:
        cik, facts = parse_companyfacts(content)
    except CompanyFactsParseError as exc:
        await repository.mark_artifact(
            session,
            artifact.artifact_id,
            ParserStatus.FAILED,
            parser_version=COMPANYFACTS_PARSER_VERSION,
            error=str(exc),
        )
        raise IngestionFailedError(str(exc)) from exc

    issuer_id = await repository.ensure_sec_issuer(session, cik, issuer_name)
    inserted = await repository.insert_raw_facts(
        session, issuer_id, facts, raw_artifact_id=artifact.artifact_id
    )
    linked = await repository.link_facts_to_filings(session, issuer_id)
    await repository.mark_artifact(
        session,
        artifact.artifact_id,
        ParserStatus.PARSED,
        parser_version=COMPANYFACTS_PARSER_VERSION,
    )
    return CompanyFactsIngestResult(
        cik=cik, facts_seen=len(facts), facts_inserted=inserted, facts_linked=linked
    )
