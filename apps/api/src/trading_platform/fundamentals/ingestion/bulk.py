"""Import issuers from SEC bulk ZIPs a person has already downloaded (M8.11, M8.98 step 24).

Nothing here touches the network. ``submissions.zip`` and ``companyfacts.zip`` are read through
``BulkArchive`` (size, ratio, name and total limits), and each member goes through the same
ingestion functions the online path uses, so a bulk-imported issuer and a fetched one are stored
identically: raw bytes first, then parse, idempotent on re-run.

One issuer is one transaction. A member that is refused or fails to parse is reported against its
CIK and the import goes on with the rest; a parse failure keeps its raw artifact marked FAILED, as
everywhere else (M8.12), and is committed on purpose.

KNOWN LIMIT, not hidden: every filing in an archive is first observed NOW. The point-in-time rule
(M8.31) is ``max(accepted_at, first_observed_at)``, so a bulk-imported history only becomes
"knowable" at the import time, and a read as of a past date finds nothing for it. Latest-known
reads are correct. Backtest use of backfilled history needs the explicit backfill policy that is
not built.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.fundamentals.domain.filings import FilingIdentityError, normalize_cik
from trading_platform.fundamentals.ingestion import repository
from trading_platform.fundamentals.ingestion.archive import (
    ArchiveLimits,
    ArchiveRejected,
    BulkArchive,
)
from trading_platform.fundamentals.ingestion.jobs import (
    IngestionFailedError,
    ingest_companyfacts,
    ingest_history_shard,
    ingest_submissions,
)
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore

logger = logging.getLogger(__name__)


@dataclass
class CikOutcome:
    cik: str
    filings_inserted: int = 0
    filings_updated: int = 0
    filings_unchanged: int = 0
    shards_imported: int = 0
    facts_seen: int = 0
    facts_inserted: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class BulkImportReport:
    outcomes: list[CikOutcome] = field(default_factory=list)
    rejections: list[tuple[str, str, str, str]] = field(
        default_factory=list
    )  # archive, member, ...
    bytes_read: int = 0
    ignored_members: int = 0


def _locator(archive: BulkArchive, member: str) -> str:
    return f"bulk-archive:{archive.path.name}/{member}"


def _entity_name(content: bytes, cik: str) -> str:
    try:
        payload = json.loads(content)
        name = payload.get("entityName") if isinstance(payload, dict) else None
    except (ValueError, UnicodeDecodeError):
        name = None
    return name.strip() if isinstance(name, str) and name.strip() else f"CIK {cik}"


async def _import_cik(
    session: AsyncSession,
    store: RawArtifactStore,
    cik: str,
    submissions: BulkArchive | None,
    companyfacts: BulkArchive | None,
    retrieved_at: datetime,
    outcome: CikOutcome,
) -> None:
    def note(archive: BulkArchive, member: str, exc: Exception) -> None:
        outcome.errors.append(f"{archive.path.name}/{member}: {exc}")

    if submissions is not None:
        main = submissions.main_member(cik)
        if main is None:
            outcome.errors.append(f"{submissions.path.name}: no submissions file for CIK {cik}")
        else:
            try:
                result = await ingest_submissions(
                    session,
                    store,
                    content=submissions.read(main),
                    source_url=_locator(submissions, main),
                    retrieved_at=retrieved_at,
                )
                outcome.filings_inserted += result.inserted
                outcome.filings_updated += result.updated
                outcome.filings_unchanged += result.unchanged
            except (ArchiveRejected, IngestionFailedError) as exc:
                note(submissions, main, exc)
        for shard in submissions.shard_members(cik):
            try:
                shard_result = await ingest_history_shard(
                    session,
                    store,
                    content=submissions.read(shard),
                    cik=cik,
                    source_url=_locator(submissions, shard),
                    retrieved_at=retrieved_at,
                )
                outcome.shards_imported += 1
                outcome.filings_inserted += shard_result.inserted
                outcome.filings_updated += shard_result.updated
                outcome.filings_unchanged += shard_result.unchanged
            except (ArchiveRejected, IngestionFailedError) as exc:
                note(submissions, shard, exc)

    if companyfacts is not None:
        member = companyfacts.main_member(cik)
        if member is None:
            outcome.errors.append(f"{companyfacts.path.name}: no company facts for CIK {cik}")
            return
        try:
            content = companyfacts.read(member)
            known = await repository.find_sec_issuer(session, cik)
            facts_result = await ingest_companyfacts(
                session,
                store,
                content=content,
                source_url=_locator(companyfacts, member),
                retrieved_at=retrieved_at,
                issuer_name=f"CIK {cik}" if known else _entity_name(content, cik),
            )
            outcome.facts_seen += facts_result.facts_seen
            outcome.facts_inserted += facts_result.facts_inserted
        except (ArchiveRejected, IngestionFailedError) as exc:
            note(companyfacts, member, exc)


async def import_bulk(
    factory: async_sessionmaker[AsyncSession],
    store: RawArtifactStore,
    *,
    submissions_zip: Path | None,
    companyfacts_zip: Path | None,
    retrieved_at: datetime,
    ciks: Sequence[str] | None = None,
    limits: ArchiveLimits | None = None,
) -> BulkImportReport:
    """Import ``ciks`` (every CIK the archives hold when None) from the given archives.

    Submissions are imported before company facts for the same CIK, so the facts find their filings
    and the issuer already has its real name. Raises ``ArchiveRejected`` only when an archive cannot
    be opened at all; everything below that is reported per CIK.
    """

    if submissions_zip is None and companyfacts_zip is None:
        raise ValueError("give at least one archive to import from")
    if retrieved_at.tzinfo is None:
        raise ValueError("retrieved_at must be timezone-aware")
    try:
        wanted = None if ciks is None else sorted({normalize_cik(c) for c in ciks})
    except FilingIdentityError as exc:
        raise ValueError(str(exc)) from exc

    report = BulkImportReport()
    submissions = BulkArchive(submissions_zip, limits) if submissions_zip else None
    try:
        companyfacts = BulkArchive(companyfacts_zip, limits) if companyfacts_zip else None
    except ArchiveRejected:
        if submissions is not None:
            submissions.close()
        raise
    archives = [a for a in (submissions, companyfacts) if a is not None]
    try:
        available = sorted({c for a in archives for c in a.ciks()})
        targets = available if wanted is None else wanted
        for cik in targets:
            outcome = CikOutcome(cik)
            report.outcomes.append(outcome)
            async with factory() as session:
                try:
                    await _import_cik(
                        session, store, cik, submissions, companyfacts, retrieved_at, outcome
                    )
                except Exception as exc:  # one issuer's failure must not stop the others
                    await session.rollback()
                    logger.exception("fundamentals.bulk.issuer_failed cik=%s", cik)
                    outcome.errors.append(f"database: {type(exc).__name__}: {exc}")
                else:
                    await session.commit()
        for archive in archives:
            report.bytes_read += archive.bytes_read
            report.ignored_members += archive.ignored
            report.rejections.extend(
                (archive.path.name, member, reason.value, detail)
                for member, reason, detail in archive.rejections
            )
    finally:
        for archive in archives:
            archive.close()
    return report
