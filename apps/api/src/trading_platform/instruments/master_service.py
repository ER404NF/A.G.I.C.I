"""Instrument-master orchestration behind the ``instrument-master`` CLI (M3.18, M3.20).

Pipeline for one snapshot: import (raw file -> anomaly gates -> staging) -> reconcile plan
(dry run) -> apply -> rebuild search projection -> compute build id. Failure of the
anomaly gates leaves a REJECTED snapshot and stops there: nothing downstream runs.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.data_sources.directory_fetch import (
    FetchedBody,
    FetchError,
    HttpDirectoryFetcher,
    NotModified,
    filename_from_url,
)
from trading_platform.instruments.anomaly import AnomalyThresholds
from trading_platform.instruments.build_id import current_build_id
from trading_platform.instruments.config import InstrumentMasterConfig
from trading_platform.instruments.enums import CandidateStatus, IngestStatus
from trading_platform.instruments.import_service import ImportOutcome, import_snapshot
from trading_platform.instruments.models import (
    Instrument,
    InstrumentReconciliationCandidate,
    InstrumentSearchDocument,
    SourceSnapshot,
)
from trading_platform.instruments.reconcile_service import apply_plan, build_plan
from trading_platform.instruments.reference_reconcile import (
    apply_reference_plan,
    build_reference_plan,
)
from trading_platform.instruments.search import rebuild_search_index
from trading_platform.instruments.sec_enrichment import (
    SEC_SOURCE_ID,
    apply_sec_plan,
    build_sec_plan,
)
from trading_platform.instruments.source_health import (
    OUTCOME_BLOCKED,
    OUTCOME_FAILED,
    OUTCOME_NOT_MODIFIED,
    OUTCOME_OK,
    record_check,
)
from trading_platform.instruments.sources.base import RawSnapshot, SnapshotStore
from trading_platform.instruments.sources.reference_sources import REFERENCE_PARSERS
from trading_platform.instruments.sources.us_listed import (
    ISO_MIC_SOURCE_ID,
    KAP_SOURCE_ID,
    NASDAQ_LISTED_SOURCE_ID,
    NASDAQ_OTHER_LISTED_SOURCE_ID,
    PARSER_VERSIONS,
    parser_id_for,
)
from trading_platform.instruments.venue_registry import apply_venue_plan, build_venue_plan

RECONCILABLE_SOURCES = frozenset(
    {NASDAQ_LISTED_SOURCE_ID, NASDAQ_OTHER_LISTED_SOURCE_ID, KAP_SOURCE_ID}
)


@dataclass
class RefreshResult:
    outcome: str  # STAGED | REJECTED | UNCHANGED
    snapshot_id: str
    record_count: int = 0
    anomalies: str | None = None
    plan: dict[str, int] | None = None
    plan_warnings: list[str] = field(default_factory=list)
    applied: bool = False
    search_documents: int | None = None
    build_id: str | None = None
    note: str | None = None


async def refresh_from_snapshot(
    factory: async_sessionmaker[AsyncSession],
    store: SnapshotStore,
    source_id: str,
    snapshot: RawSnapshot,
    *,
    now: datetime,
    dry_run: bool = False,
    snapshot_only: bool = False,
    thresholds: AnomalyThresholds | None = None,
) -> RefreshResult:
    imported = await import_snapshot(factory, store, source_id, snapshot, thresholds)
    result = RefreshResult(
        outcome=imported.outcome.value,
        snapshot_id=imported.snapshot_id,
        record_count=imported.record_count,
        anomalies=imported.report.summary()
        if imported.report and imported.report.blocked
        else None,
    )
    if imported.outcome is ImportOutcome.REJECTED:
        result.note = "rejected by the anomaly gates; nothing was reconciled"
        await record_check(
            factory,
            source_id,
            OUTCOME_BLOCKED,
            now=now,
            detail=result.anomalies or "rejected by validation",
        )
        return result
    await record_check(
        factory,
        source_id,
        OUTCOME_OK,
        now=now,
        snapshot_id=uuid.UUID(imported.snapshot_id),
        record_count=imported.record_count,
        content_sha256=snapshot.sha256,
        parser_version=PARSER_VERSIONS[source_id],
    )
    if imported.outcome is ImportOutcome.UNCHANGED:
        # identical bytes were imported before. If that snapshot was only STAGED (an earlier
        # --dry-run/--snapshot-only), a real run must still reconcile it; if it is already
        # RECONCILED there is nothing left to do.
        async with factory() as session:
            existing = await session.get(SourceSnapshot, uuid.UUID(imported.snapshot_id))
        if existing is None or existing.ingest_status != IngestStatus.STAGED.value:
            result.note = "identical content was already imported and reconciled"
            return result
        result.note = "identical content was staged earlier; reconciling it now"
    if snapshot_only:
        result.note = "snapshot stored and staged; reconciliation skipped (--snapshot-only)"
        return result
    if source_id == SEC_SOURCE_ID:
        return await _reconcile_sec(factory, uuid.UUID(imported.snapshot_id), result, dry_run)
    if source_id in REFERENCE_PARSERS:
        snapshot_uuid = uuid.UUID(imported.snapshot_id)
        return await _reconcile_reference(factory, snapshot_uuid, result, dry_run, now)
    if source_id == ISO_MIC_SOURCE_ID:
        return await _reconcile_venues(
            factory, uuid.UUID(imported.snapshot_id), result, dry_run, now
        )
    if source_id not in RECONCILABLE_SOURCES:
        result.note = "staged only: this source is not reconciled"
        return result

    snapshot_id = uuid.UUID(imported.snapshot_id)
    plan = await build_plan(factory, [snapshot_id])
    result.plan = plan.summary()
    result.plan_warnings = [f"{w.code}: {w.message}" for w in plan.warnings]
    if dry_run:
        result.note = "dry run: nothing was applied to canonical tables"
        return result

    await apply_plan(factory, plan, [snapshot_id], observed_at=now)
    result.applied = True
    async with factory() as session:
        result.search_documents = await rebuild_search_index(session, now=now)
        await session.commit()
    async with factory() as session:
        result.build_id = await current_build_id(session)
    return result


async def _reconcile_sec(
    factory: async_sessionmaker[AsyncSession],
    snapshot_id: uuid.UUID,
    result: RefreshResult,
    dry_run: bool,
) -> RefreshResult:
    """SEC files enrich ISSUERS/CIKs on instruments that already exist (M3.8.1)."""

    plan = await build_sec_plan(factory, snapshot_id)
    result.plan = plan.summary()
    result.plan_warnings = [f"{w.code}: {w.message}" for w in plan.warnings]
    if dry_run:
        result.note = "dry run: no issuers or links were written"
        return result
    await apply_sec_plan(factory, plan, snapshot_id)
    result.applied = True
    async with factory() as session:
        result.build_id = await current_build_id(session)
    return result


async def _reconcile_reference(
    factory: async_sessionmaker[AsyncSession],
    snapshot_id: uuid.UUID,
    result: RefreshResult,
    dry_run: bool,
    now: datetime,
) -> RefreshResult:
    """Coinbase / ECB / Treasury: identity-only instruments keyed by their own natural key."""

    plan = await build_reference_plan(factory, snapshot_id, today=now.date())
    result.plan = plan.summary()
    result.plan_warnings = [f"{w.code}: {w.message}" for w in plan.warnings]
    if dry_run:
        result.note = "dry run: nothing was applied to canonical tables"
        return result
    await apply_reference_plan(factory, plan, snapshot_id, observed_at=now)
    result.applied = True
    async with factory() as session:
        result.search_documents = await rebuild_search_index(session, now=now)
        await session.commit()
    async with factory() as session:
        result.build_id = await current_build_id(session)
    return result


async def _reconcile_venues(
    factory: async_sessionmaker[AsyncSession],
    snapshot_id: uuid.UUID,
    result: RefreshResult,
    dry_run: bool,
    now: datetime,
) -> RefreshResult:
    """The MIC registry creates/updates VENUES only; instruments are untouched (M3.2.1)."""

    plan = await build_venue_plan(factory, snapshot_id)
    result.plan = plan.summary()
    result.plan_warnings = [f"{w.code}: {w.message}" for w in plan.warnings]
    if dry_run:
        result.note = "dry run: no venues were written"
        return result
    await apply_venue_plan(factory, plan, snapshot_id, observed_at=now)
    result.applied = True
    if plan.updated:  # venue names/countries are part of the search projection
        async with factory() as session:
            result.search_documents = await rebuild_search_index(session, now=now)
            await session.commit()
    async with factory() as session:
        result.build_id = await current_build_id(session)
    return result


async def rebuild_index(
    factory: async_sessionmaker[AsyncSession], *, now: datetime
) -> tuple[int, str]:
    async with factory() as session:
        documents = await rebuild_search_index(session, now=now)
        await session.commit()
    async with factory() as session:
        return documents, await current_build_id(session)


async def status(session: AsyncSession) -> dict[str, Any]:
    latest: dict[str, dict[str, Any]] = {}
    rows = (
        (
            await session.execute(
                select(SourceSnapshot).order_by(
                    SourceSnapshot.source_id, SourceSnapshot.retrieved_at
                )
            )
        )
        .scalars()
        .all()
    )
    for snapshot in rows:
        entry = latest.setdefault(
            snapshot.source_id, {"snapshots": 0, "rejected": 0, "last_accepted": None}
        )
        entry["snapshots"] += 1
        if snapshot.ingest_status == IngestStatus.REJECTED.value:
            entry["rejected"] += 1
        if snapshot.ingest_status in (IngestStatus.STAGED.value, IngestStatus.RECONCILED.value):
            entry["last_accepted"] = {
                "snapshot_id": str(snapshot.snapshot_id),
                "status": snapshot.ingest_status,
                "retrieved_at": snapshot.retrieved_at.isoformat(),
                "record_count": snapshot.record_count,
            }
    return {
        "sources": latest,
        "instruments": (
            await session.execute(select(func.count()).select_from(Instrument))
        ).scalar_one(),
        "search_documents": (
            await session.execute(select(func.count()).select_from(InstrumentSearchDocument))
        ).scalar_one(),
        "pending_candidates": (
            await session.execute(
                select(func.count())
                .select_from(InstrumentReconciliationCandidate)
                .where(InstrumentReconciliationCandidate.status == CandidateStatus.PENDING.value)
            )
        ).scalar_one(),
        "build_id": await current_build_id(session),
    }


# -- network refresh ---------------------------------------------------------------------
DEFAULT_SOURCE_ORDER = (
    ISO_MIC_SOURCE_ID,  # venues first, so listings resolve against the registry
    NASDAQ_LISTED_SOURCE_ID,
    NASDAQ_OTHER_LISTED_SOURCE_ID,
    "sec_company_tickers_exchange",
    "coinbase_public_products",
    "ecb_fx_reference_series",
    "treasury_auctions",
)


@dataclass
class SourceRefresh:
    source_id: str
    status: str  # OK | NOT_MODIFIED | FAILED | DISABLED_IN_MODE
    detail: str | None = None
    result: RefreshResult | None = None


def _to_snapshot(source_id: str, fetched: FetchedBody, now: datetime) -> RawSnapshot:
    return RawSnapshot(
        source_id=source_id,
        source_uri=fetched.url,
        content=fetched.content,
        retrieved_at=now,
        filename=filename_from_url(fetched.url),
        http_etag=fetched.etag,
        http_last_modified=fetched.last_modified,
    )


async def _previous_validators(
    factory: async_sessionmaker[AsyncSession], source_id: str
) -> tuple[str | None, str | None]:
    async with factory() as session:
        row = (
            await session.execute(
                select(SourceSnapshot.http_etag, SourceSnapshot.http_last_modified)
                .where(
                    SourceSnapshot.source_id == source_id,
                    SourceSnapshot.ingest_status.in_(
                        (IngestStatus.STAGED.value, IngestStatus.RECONCILED.value)
                    ),
                )
                .order_by(SourceSnapshot.retrieved_at.desc())
                .limit(1)
            )
        ).first()
    return (row[0], row[1]) if row else (None, None)


async def refresh_sources(
    factory: async_sessionmaker[AsyncSession],
    store: SnapshotStore,
    fetcher: HttpDirectoryFetcher,
    config: InstrumentMasterConfig,
    source_ids: Sequence[str],
    *,
    now: datetime,
    user_agents: Mapping[str, str] | None = None,
    dry_run: bool = False,
    snapshot_only: bool = False,
    deployment_mode: str = "LOCAL_PERSONAL",
) -> list[SourceRefresh]:
    """Fetch and process each source independently: one failing source never rolls back or
    blocks another (M3.20 "failure of optional sources does not roll back successful ones").
    A source that is not allowed in ``deployment_mode`` is reported ``DISABLED_IN_MODE`` and never
    contacted (M3 test 027)."""

    outcomes: list[SourceRefresh] = []
    for source_id in source_ids:
        source = config.sources.get(source_id)
        if source is None:
            outcomes.append(SourceRefresh(source_id, "FAILED", "not configured"))
            continue
        if not source.allowed_in(deployment_mode):
            detail = f"not allowed in deployment mode {deployment_mode}: {source.rights_note}"
            outcomes.append(SourceRefresh(source_id, "DISABLED_IN_MODE", detail))
            continue
        try:
            parser_id_for(source_id)
        except ValueError:
            # nothing is downloaded that cannot be read: a source without a parser is a recorded
            # failure
            detail = f"no parser exists for this source; {source.last_verified}"
            outcomes.append(SourceRefresh(source_id, "FAILED", detail))
            await record_check(factory, source_id, OUTCOME_FAILED, now=now, detail=detail)
            continue
        agent = (user_agents or {}).get(source_id)
        if source.host.endswith("sec.gov") and agent is None:
            # the SEC requires a declared identity; without one we do not contact it at all
            detail = "SEC_USER_AGENT_APP_NAME/CONTACT_EMAIL not set"
            outcomes.append(SourceRefresh(source_id, "FAILED", detail))
            await record_check(factory, source_id, OUTCOME_FAILED, now=now, detail=detail)
            continue
        etag, last_modified = await _previous_validators(factory, source_id)
        try:
            fetched = await fetcher.fetch(
                source.default_url,
                previous_etag=etag,
                previous_last_modified=last_modified,
                user_agent=agent,
            )
        except FetchError as exc:
            outcomes.append(SourceRefresh(source_id, "FAILED", str(exc)))
            await record_check(factory, source_id, OUTCOME_FAILED, now=now, detail=str(exc))
            continue
        if isinstance(fetched, NotModified):
            outcomes.append(SourceRefresh(source_id, "NOT_MODIFIED", "304 Not Modified"))
            await record_check(factory, source_id, OUTCOME_NOT_MODIFIED, now=now)
            continue
        try:
            result = await refresh_from_snapshot(
                factory,
                store,
                source_id,
                _to_snapshot(source_id, fetched, now),
                now=now,
                dry_run=dry_run,
                snapshot_only=snapshot_only,
                thresholds=config.thresholds(),
            )
        except Exception as exc:  # noqa: BLE001 - isolate one source's failure from the rest
            outcomes.append(SourceRefresh(source_id, "FAILED", f"{type(exc).__name__}"))
            await record_check(
                factory, source_id, OUTCOME_FAILED, now=now, detail=type(exc).__name__
            )
            continue
        outcomes.append(
            SourceRefresh(
                source_id, "FAILED" if result.outcome == "REJECTED" else "OK", None, result
            )
        )
    return outcomes


async def check_source(
    fetcher: HttpDirectoryFetcher,
    config: InstrumentMasterConfig,
    source_id: str,
    *,
    now: datetime,
    user_agent: str | None = None,
) -> dict[str, Any]:
    """``source-check``: fetch and validate WITHOUT storing anything."""

    from trading_platform.instruments.anomaly import evaluate_anomaly_gates
    from trading_platform.instruments.sources.us_listed import analyze_snapshot

    source = config.sources.get(source_id)
    if source is None:
        return {"source_id": source_id, "ok": False, "detail": "not configured"}
    try:
        if source.host.endswith("sec.gov") and user_agent is None:
            return {"source_id": source_id, "ok": False, "detail": "SEC user agent not configured"}
        fetched = await fetcher.fetch(source.default_url, user_agent=user_agent)
    except FetchError as exc:
        return {"source_id": source_id, "ok": False, "detail": str(exc)}
    if isinstance(fetched, NotModified):  # pragma: no cover - no validators are sent here
        return {"source_id": source_id, "ok": True, "detail": "not modified"}
    snapshot = _to_snapshot(source_id, fetched, now)
    facts = analyze_snapshot(source_id, snapshot)
    report = evaluate_anomaly_gates(facts, config.thresholds())
    return {
        "source_id": source_id,
        "ok": not report.blocked,
        "bytes": len(fetched.content),
        "sha256": snapshot.sha256,
        "records": facts.record_count,
        "unparsable_rows": facts.unparsable_rows,
        "etag": fetched.etag,
        "last_modified": fetched.last_modified,
        "anomalies": report.summary() or None,
    }
