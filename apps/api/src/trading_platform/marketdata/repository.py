"""PostgreSQL operations for market-data metadata (M4.50-M4.52, M4.59-M4.60, M4.88).

Every function takes an ``AsyncSession`` and leaves commit/rollback to the caller, so a pipeline
can register files, extend coverage and record gaps in ONE transaction (M4.90: manifest
publication precedes the coverage update).

Design rules:

* registering a file is idempotent by its path; the same path with a DIFFERENT hash is an error
  (a published file is immutable) and is never overwritten;
* ``latest_*`` upserts only move forward: an older event can never replace a newer one, so a
  late or replayed message cannot make the cache go backwards;
* coverage is stored as merged intervals and never claims completeness (gaps stay
  authoritative for known holes);
* gap detection is repeatable: re-recording the same window updates it instead of adding a row.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Integer, and_, cast, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.marketdata.corporate_actions import CorporateAction, CorporateActionType
from trading_platform.marketdata.db_models import (
    CorporateActionRow,
    LatestMarketBar,
    LatestMarketQuote,
    LatestMarketTrade,
    MarketDataCoverage,
    MarketDataFile,
    MarketDataGap,
    MarketDataIngestRun,
    MarketDataRawArtifact,
    MarketSession,
)
from trading_platform.marketdata.enums import GapReason, GapStatus, MarketDataQuality
from trading_platform.marketdata.gaps import DetectedGap
from trading_platform.marketdata.models import MarketBar, MarketQuote, MarketTrade
from trading_platform.marketdata.parquet_store import FileManifestEntry
from trading_platform.marketdata.session_memory import assert_storable

if TYPE_CHECKING:
    from trading_platform.marketdata.calendar import SessionCalendar, SessionRow

NOT_APPLICABLE = -1  # timeframe sentinel for kinds without one (a PK cannot hold NULL)
NO_ADJUSTMENT = ""
_OPEN_STATUSES = (
    GapStatus.OPEN.value,
    GapStatus.WAITING_PROVIDER_WINDOW.value,
    GapStatus.REPAIRING.value,
)
#: the gaps nobody has finished: what the repair scanner and the doctor look at
UNFINISHED_GAP_STATUSES = _OPEN_STATUSES


class ManifestConflictError(Exception):
    """A registered file path already exists with different content."""


# -- file manifests ---------------------------------------------------------------------------
async def register_files(
    session: AsyncSession,
    entries: Iterable[FileManifestEntry],
    *,
    build_id: str,
) -> int:
    """Register published files; returns how many were NEW. Re-registering an identical file
    is a no-op, so a retried pipeline cannot double-register."""

    created = 0
    for entry in entries:
        existing = (
            await session.execute(
                select(MarketDataFile).where(MarketDataFile.file_path == entry.file_path)
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.content_sha256 != entry.content_sha256:
                raise ManifestConflictError(f"{entry.file_path} is already registered differently")
            if existing.superseded_at is not None:
                existing.superseded_at = None  # the identical content is active again
            continue
        session.add(
            MarketDataFile(
                data_kind=entry.data_kind,
                provider_id=entry.provider_id,
                feed_id=entry.feed_id,
                timeframe_seconds=entry.timeframe_seconds,
                partition_path=entry.partition_path,
                file_path=entry.file_path,
                content_sha256=entry.content_sha256,
                row_count=entry.row_count,
                min_event_ns=entry.min_event_ns,
                max_event_ns=entry.max_event_ns,
                schema_version=entry.schema_version,
                build_id=build_id,
            )
        )
        created += 1
    await session.flush()
    return created


async def supersede_files(
    session: AsyncSession, file_paths: Iterable[str], *, now: datetime
) -> int:
    """Mark files superseded (compaction). Old FILES are deleted only after this, by the caller."""

    paths = list(file_paths)
    if not paths:
        return 0
    result = await session.execute(
        update(MarketDataFile)
        .where(MarketDataFile.file_path.in_(paths), MarketDataFile.superseded_at.is_(None))
        .values(superseded_at=now)
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def active_manifest_entries(
    session: AsyncSession, *, data_kind: str = "bars"
) -> list[FileManifestEntry]:
    rows = (
        (
            await session.execute(
                select(MarketDataFile)
                .where(
                    MarketDataFile.data_kind == data_kind,
                    MarketDataFile.superseded_at.is_(None),
                )
                .order_by(MarketDataFile.file_path)
            )
        )
        .scalars()
        .all()
    )
    return [
        FileManifestEntry(
            data_kind=r.data_kind,
            provider_id=r.provider_id,
            feed_id=r.feed_id,
            timeframe_seconds=r.timeframe_seconds,
            partition_path=r.partition_path,
            file_path=r.file_path,
            content_sha256=r.content_sha256,
            row_count=r.row_count,
            min_event_ns=r.min_event_ns,
            max_event_ns=r.max_event_ns,
            schema_version=r.schema_version,
        )
        for r in rows
    ]


# -- coverage ---------------------------------------------------------------------------------
async def extend_coverage(
    session: AsyncSession,
    *,
    instrument_id: uuid.UUID,
    provider_id: str,
    feed_id: str,
    data_kind: str,
    timeframe_seconds: int | None,
    adjustment_mode: str | None,
    start_ns: int,
    end_ns: int,
    quality: MarketDataQuality,
    verified_at: datetime,
) -> tuple[int, int]:
    """Add ``[start_ns, end_ns)`` to the series' coverage, merging every interval it touches.
    Returns the merged interval. Coverage does NOT mean complete: see the gap table."""

    if not start_ns < end_ns:
        raise ValueError("coverage range must be non-empty")
    timeframe = NOT_APPLICABLE if timeframe_seconds is None else timeframe_seconds
    adjustment = adjustment_mode or NO_ADJUSTMENT
    key = and_(
        MarketDataCoverage.instrument_id == instrument_id,
        MarketDataCoverage.provider_id == provider_id,
        MarketDataCoverage.feed_id == feed_id,
        MarketDataCoverage.data_kind == data_kind,
        MarketDataCoverage.timeframe_seconds == timeframe,
        MarketDataCoverage.adjustment_mode == adjustment,
    )
    touching = (
        (
            await session.execute(
                select(MarketDataCoverage).where(
                    key,
                    MarketDataCoverage.coverage_start_ns <= end_ns,
                    MarketDataCoverage.coverage_end_ns >= start_ns,
                )
            )
        )
        .scalars()
        .all()
    )
    merged_start = min([start_ns, *(r.coverage_start_ns for r in touching)])
    merged_end = max([end_ns, *(r.coverage_end_ns for r in touching)])
    for row in touching:
        await session.delete(row)
    await session.flush()
    session.add(
        MarketDataCoverage(
            instrument_id=instrument_id,
            provider_id=provider_id,
            feed_id=feed_id,
            data_kind=data_kind,
            timeframe_seconds=timeframe,
            adjustment_mode=adjustment,
            coverage_start_ns=merged_start,
            coverage_end_ns=merged_end,
            quality=quality.value,
            verified_at=verified_at,
        )
    )
    await session.flush()
    return merged_start, merged_end


async def coverage_intervals(
    session: AsyncSession,
    *,
    instrument_id: uuid.UUID,
    provider_id: str,
    feed_id: str,
    data_kind: str,
    timeframe_seconds: int | None,
    adjustment_mode: str | None,
) -> list[tuple[int, int]]:
    rows = (
        await session.execute(
            select(MarketDataCoverage.coverage_start_ns, MarketDataCoverage.coverage_end_ns)
            .where(
                MarketDataCoverage.instrument_id == instrument_id,
                MarketDataCoverage.provider_id == provider_id,
                MarketDataCoverage.feed_id == feed_id,
                MarketDataCoverage.data_kind == data_kind,
                MarketDataCoverage.timeframe_seconds
                == (NOT_APPLICABLE if timeframe_seconds is None else timeframe_seconds),
                MarketDataCoverage.adjustment_mode == (adjustment_mode or NO_ADJUSTMENT),
            )
            .order_by(MarketDataCoverage.coverage_start_ns)
        )
    ).all()
    return [(int(start), int(end)) for start, end in rows]


# -- gaps -------------------------------------------------------------------------------------
async def record_gaps(
    session: AsyncSession,
    gaps: Sequence[DetectedGap],
    *,
    instrument_id: uuid.UUID,
    provider_id: str,
    feed_id: str,
    data_kind: str,
    timeframe_seconds: int | None,
    detected_at: datetime,
) -> int:
    """Record detected gaps; returns how many were NEW. A window that is already known is left
    as it is (its status, attempts and reason are not reset), so re-scanning is harmless."""

    timeframe = NOT_APPLICABLE if timeframe_seconds is None else timeframe_seconds
    created = 0
    for gap in gaps:
        statement = (
            insert(MarketDataGap)
            .values(
                gap_id=uuid.uuid4(),
                instrument_id=instrument_id,
                provider_id=provider_id,
                feed_id=feed_id,
                data_kind=data_kind,
                timeframe_seconds=timeframe,
                start_ns=gap.start_ns,
                end_ns=gap.end_ns,
                reason=gap.reason.value,
                status=GapStatus.OPEN.value,
                detected_at=detected_at,
                details={"missing_buckets": gap.missing_buckets},
            )
            .on_conflict_do_nothing(
                index_elements=[
                    "instrument_id",
                    "provider_id",
                    "feed_id",
                    "data_kind",
                    "timeframe_seconds",
                    "start_ns",
                    "end_ns",
                ]
            )
            .returning(MarketDataGap.gap_id)
        )
        if (await session.execute(statement)).first() is not None:
            created += 1
    return created


async def set_gap_status(
    session: AsyncSession,
    gap_id: uuid.UUID,
    status: GapStatus,
    *,
    now: datetime,
    reason: GapReason | None = None,
) -> None:
    gap = await session.get(MarketDataGap, gap_id)
    if gap is None:
        raise LookupError(f"unknown gap {gap_id}")
    if gap.status == GapStatus.RESOLVED.value and status is not GapStatus.RESOLVED:
        raise ValueError("a resolved gap is not reopened; detect a new one instead")
    gap.status = status.value
    gap.last_attempt_at = now
    if reason is not None:
        gap.reason = reason.value
    if status in (GapStatus.RESOLVED, GapStatus.UNRESOLVABLE):
        gap.resolved_at = now


async def open_gaps(
    session: AsyncSession,
    *,
    instrument_id: uuid.UUID,
    provider_id: str,
    feed_id: str,
    data_kind: str,
) -> list[MarketDataGap]:
    return list(
        (
            await session.execute(
                select(MarketDataGap)
                .where(
                    MarketDataGap.instrument_id == instrument_id,
                    MarketDataGap.provider_id == provider_id,
                    MarketDataGap.feed_id == feed_id,
                    MarketDataGap.data_kind == data_kind,
                    MarketDataGap.status.in_(_OPEN_STATUSES),
                )
                .order_by(MarketDataGap.start_ns)
            )
        )
        .scalars()
        .all()
    )


async def repairable_gaps(
    session: AsyncSession,
    *,
    reasons: Sequence[str],
    attempted_before: datetime,
    max_provider_attempts: int,
    limit: int,
) -> list[MarketDataGap]:
    """Unfinished gaps (OPEN, WAITING_PROVIDER_WINDOW or REPAIRING) of the given reasons that were
    last tried at or before ``attempted_before`` (or never), and whose provider attempts are not
    used up. Never-tried gaps come first, then the least recently tried, so a few stubborn gaps
    cannot starve the rest. The cut-off is the caller's backoff."""

    provider_attempts = func.coalesce(
        cast(MarketDataGap.details["provider_attempts"].astext, Integer), 0
    )
    return list(
        (
            await session.execute(
                select(MarketDataGap)
                .where(
                    MarketDataGap.reason.in_(list(reasons)),
                    MarketDataGap.status.in_(_OPEN_STATUSES),
                    or_(
                        MarketDataGap.last_attempt_at.is_(None),
                        MarketDataGap.last_attempt_at <= attempted_before,
                    ),
                    provider_attempts < max_provider_attempts,
                )
                .order_by(
                    MarketDataGap.last_attempt_at.asc().nulls_first(),
                    MarketDataGap.detected_at,
                    MarketDataGap.start_ns,
                )
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )


# -- latest state (forward-only) --------------------------------------------------------------
async def upsert_latest_quote(session: AsyncSession, quote: MarketQuote) -> bool:
    """True when the row changed; False when ``quote`` was older than what is stored."""

    assert_storable(quote.provider_id)

    values = {
        "instrument_id": quote.instrument_id,
        "provider_id": quote.provider_id,
        "feed_id": quote.feed_id,
        "bid_price": quote.bid_price,
        "bid_size": quote.bid_size,
        "ask_price": quote.ask_price,
        "ask_size": quote.ask_size,
        "event_time_ns": quote.event_time_ns,
        "received_at_ns": quote.received_at_ns,
        "quality": quote.quality.value,
    }
    upsert = insert(LatestMarketQuote).values(**values)
    statement = upsert.on_conflict_do_update(
        index_elements=["instrument_id", "provider_id", "feed_id"],
        set_={
            k: v for k, v in values.items() if k not in ("instrument_id", "provider_id", "feed_id")
        },
        where=LatestMarketQuote.event_time_ns <= quote.event_time_ns,
    ).returning(LatestMarketQuote.instrument_id)
    return (await session.execute(statement)).first() is not None


async def upsert_latest_trade(session: AsyncSession, trade: MarketTrade) -> bool:
    assert_storable(trade.provider_id)
    values = {
        "instrument_id": trade.instrument_id,
        "provider_id": trade.provider_id,
        "feed_id": trade.feed_id,
        "price": trade.price,
        "size": trade.size,
        "provider_trade_id": trade.provider_trade_id,
        "event_time_ns": trade.event_time_ns,
        "received_at_ns": trade.received_at_ns,
        "quality": trade.quality.value,
    }
    upsert = insert(LatestMarketTrade).values(**values)
    statement = upsert.on_conflict_do_update(
        index_elements=["instrument_id", "provider_id", "feed_id"],
        set_={
            k: v for k, v in values.items() if k not in ("instrument_id", "provider_id", "feed_id")
        },
        where=LatestMarketTrade.event_time_ns <= trade.event_time_ns,
    ).returning(LatestMarketTrade.instrument_id)
    return (await session.execute(statement)).first() is not None


async def upsert_latest_bar(session: AsyncSession, bar: MarketBar) -> bool:
    """Newer bar start wins; for the same bar the higher revision wins."""

    assert_storable(bar.provider_id)

    values = {
        "instrument_id": bar.instrument_id,
        "provider_id": bar.provider_id,
        "feed_id": bar.feed_id,
        "timeframe_seconds": bar.timeframe_seconds,
        "bar_start_ns": bar.bar_start_ns,
        "bar_end_ns": bar.bar_end_ns,
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "volume": bar.volume,
        "revision": bar.revision,
        "settlement_state": bar.settlement_state.value,
        "last_observed_at_ns": bar.last_observed_at_ns,
        "quality": bar.quality.value,
    }
    key = ["instrument_id", "provider_id", "feed_id", "timeframe_seconds"]
    upsert = insert(LatestMarketBar).values(**values)
    statement = upsert.on_conflict_do_update(
        index_elements=key,
        set_={k: v for k, v in values.items() if k not in key},
        where=or_(
            LatestMarketBar.bar_start_ns < bar.bar_start_ns,
            and_(
                LatestMarketBar.bar_start_ns == bar.bar_start_ns,
                LatestMarketBar.revision <= bar.revision,
            ),
        ),
    ).returning(LatestMarketBar.instrument_id)
    return (await session.execute(statement)).first() is not None


# -- ingest runs ------------------------------------------------------------------------------
async def start_ingest_run(
    session: AsyncSession,
    *,
    provider_id: str,
    data_kind: str,
    normalization_version: str,
    now: datetime,
    feed_id: str | None = None,
    instrument_id: uuid.UUID | None = None,
    requested_start_ns: int | None = None,
    requested_end_ns: int | None = None,
) -> uuid.UUID:
    run = MarketDataIngestRun(
        provider_id=provider_id,
        feed_id=feed_id,
        data_kind=data_kind,
        instrument_id=instrument_id,
        requested_start_ns=requested_start_ns,
        requested_end_ns=requested_end_ns,
        started_at=now,
        status="RUNNING",
        normalization_version=normalization_version,
    )
    session.add(run)
    await session.flush()
    return run.ingest_run_id


async def finish_ingest_run(
    session: AsyncSession,
    run_id: uuid.UUID,
    *,
    now: datetime,
    ok: bool,
    request_count: int = 0,
    row_count: int = 0,
    warning_count: int = 0,
    error_summary: str | None = None,
) -> None:
    run = await session.get(MarketDataIngestRun, run_id)
    if run is None:
        raise LookupError(f"unknown ingest run {run_id}")
    run.completed_at = now
    run.status = "SUCCEEDED" if ok else "FAILED"
    run.request_count = request_count
    run.row_count = row_count
    run.warning_count = warning_count
    run.error_summary = error_summary[:500] if error_summary else None


# -- session calendar (M4.43) -----------------------------------------------------------------
async def store_sessions(
    session: AsyncSession,
    rows: Iterable[SessionRow],
    *,
    source_id: str,
    observed_at: datetime,
) -> int:
    """Upsert calendar rows (keyed by venue group, date and kind); returns the count written.
    A re-fetched calendar overwrites a day's times, so an early-close correction lands."""

    written = 0
    for row in rows:
        existing = await session.get(
            MarketSession, (row.venue_group, row.session_date, row.session_kind.value)
        )
        if existing is None:
            session.add(
                MarketSession(
                    venue_group=row.venue_group,
                    session_date=row.session_date,
                    session_kind=row.session_kind.value,
                    open_at=row.open_at,
                    close_at=row.close_at,
                    source_id=source_id,
                    source_observed_at=observed_at,
                )
            )
        else:
            existing.open_at, existing.close_at = row.open_at, row.close_at
            existing.source_id, existing.source_observed_at = source_id, observed_at
        written += 1
    await session.flush()
    return written


async def delete_sessions_not_listed(
    session: AsyncSession,
    venue_group: str,
    start: date,
    end: date,
    keep: set[tuple[date, str]],
) -> int:
    """Remove the stored rows of ``venue_group`` dated ``start..end`` (inclusive) that are not in
    ``keep`` (pairs of date and session kind); returns how many went.

    A refreshed calendar is authoritative for the range it covered: a day Alpaca no longer lists
    (a closure announced after the first fetch) or a session kind it no longer has must not keep
    answering "the market was open"."""

    stored = (
        (
            await session.execute(
                select(MarketSession).where(
                    MarketSession.venue_group == venue_group,
                    MarketSession.session_date >= start,
                    MarketSession.session_date <= end,
                )
            )
        )
        .scalars()
        .all()
    )
    removed = 0
    for row in stored:
        if (row.session_date, row.session_kind) not in keep:
            await session.delete(row)
            removed += 1
    await session.flush()
    return removed


async def calendar_summary(
    session: AsyncSession,
    venue_group: str,
    start: date | None = None,
    end: date | None = None,
) -> tuple[int, date | None, date | None]:
    """(rows, first date, last date) of the stored sessions of ``venue_group`` within the optional
    inclusive range: what a person asks before trusting a session label."""

    conditions = [MarketSession.venue_group == venue_group]
    if start is not None:
        conditions.append(MarketSession.session_date >= start)
    if end is not None:
        conditions.append(MarketSession.session_date <= end)
    row = (
        await session.execute(
            select(
                func.count(),
                func.min(MarketSession.session_date),
                func.max(MarketSession.session_date),
            ).where(*conditions)
        )
    ).one()
    return int(row[0]), row[1], row[2]


async def load_calendar(
    session: AsyncSession, venue_group: str, start: date, end: date
) -> SessionCalendar:
    """The stored sessions for ``[start, end]``. The calendar only claims to KNOW that range,
    so dates outside it read as UNKNOWN rather than CLOSED."""

    from trading_platform.marketdata.calendar import SessionCalendar, SessionRow
    from trading_platform.marketdata.enums import SessionKind

    stored = (
        (
            await session.execute(
                select(MarketSession)
                .where(
                    MarketSession.venue_group == venue_group,
                    MarketSession.session_date >= start,
                    MarketSession.session_date <= end,
                )
                .order_by(MarketSession.session_date)
            )
        )
        .scalars()
        .all()
    )
    return SessionCalendar(
        [
            SessionRow(
                r.venue_group, r.session_date, SessionKind(r.session_kind), r.open_at, r.close_at
            )
            for r in stored
        ],
        known_from=start,
        known_to=end,
    )


# -- corporate actions (M4.41; CLOSEOUT 04-06) -------------------------------------------------
@dataclass
class CorporateActionStoreResult:
    inserted: int = 0
    revised: int = 0  # the provider changed what it says: revision + 1, first_seen_at kept
    unchanged: int = 0  # seen again as it was: only last_seen_at moves


async def store_corporate_actions(
    session: AsyncSession,
    actions: Sequence[CorporateAction],
    *,
    observed_at: datetime,
    instrument_ids: Mapping[str, uuid.UUID],
) -> CorporateActionStoreResult:
    """Store what a provider said. ``first_seen_at`` is when THIS system first saw an action and
    never moves; a changed action is a new revision of the same row (``ingested_at`` says when that
    version was stored), a repeated one only refreshes ``last_seen_at``. The caller commits."""

    result = CorporateActionStoreResult()
    for action in actions:
        instrument_id = instrument_ids.get(action.symbol)
        row = await session.get(CorporateActionRow, (action.provider_id, action.provider_action_id))
        values: dict[str, Any] = {
            "action_type": action.action_type.value,
            "symbol": action.symbol,
            "cusip": action.cusip,
            "ex_date": action.ex_date,
            "effective_date": action.effective_date,
            "process_date": action.process_date,
            "record_date": action.record_date,
            "payable_date": action.payable_date,
            "rate": action.rate,
            "old_rate": action.old_rate,
            "new_rate": action.new_rate,
            "cash_rate": action.cash_rate,
            "details": dict(action.details),
            "content_hash": action.content_hash,
            "provider_created_at": action.provider_created_at,
        }
        if row is None:
            session.add(
                CorporateActionRow(
                    provider_id=action.provider_id,
                    provider_action_id=action.provider_action_id,
                    instrument_id=instrument_id,
                    revision=1,
                    first_seen_at=observed_at,
                    last_seen_at=observed_at,
                    ingested_at=observed_at,
                    **values,
                )
            )
            result.inserted += 1
            continue
        if instrument_id is not None and row.instrument_id is None:
            row.instrument_id = instrument_id  # the symbol entered the master since
        row.last_seen_at = observed_at
        if row.content_hash == action.content_hash:
            result.unchanged += 1
            continue
        for name, value in values.items():
            setattr(row, name, value)
        row.revision += 1
        row.ingested_at = observed_at
        result.revised += 1
    await session.flush()
    return result


async def corporate_actions_for(
    session: AsyncSession,
    instrument_id: uuid.UUID,
    *,
    action_types: Iterable[CorporateActionType] | None = None,
    known_at: datetime | None = None,
) -> list[CorporateActionRow]:
    """The instrument's actions by effective date. ``known_at`` is the point-in-time cut: only
    what this system had SEEN by then (``first_seen_at``), never what was announced later."""

    statement = select(CorporateActionRow).where(CorporateActionRow.instrument_id == instrument_id)
    if action_types is not None:
        statement = statement.where(
            CorporateActionRow.action_type.in_([t.value for t in action_types])
        )
    if known_at is not None:
        statement = statement.where(CorporateActionRow.first_seen_at <= known_at)
    statement = statement.order_by(
        CorporateActionRow.effective_date, CorporateActionRow.provider_action_id
    )
    return list((await session.execute(statement)).scalars().all())


# -- raw provider artifacts (M4.54, M4.62; CLOSEOUT 04-08) -----------------------------------------
async def register_raw_artifact(
    session: AsyncSession,
    *,
    kind: str,
    provider_id: str,
    feed_id: str,
    instrument_id: uuid.UUID | None,
    timeframe_seconds: int | None,
    window_start_ns: int | None,
    window_end_ns: int | None,
    written: Any,
    request: dict[str, Any],
    http_status: int | None,
    created_at: datetime,
) -> bool:
    """Record one stored answer; False when the same file is already registered (a repeated answer
    is one artifact, so a re-run adds no row and no file)."""

    statement = (
        insert(MarketDataRawArtifact)
        .values(
            artifact_id=uuid.uuid4(),
            kind=kind,
            provider_id=provider_id,
            feed_id=feed_id,
            instrument_id=instrument_id,
            timeframe_seconds=timeframe_seconds,
            window_start_ns=window_start_ns,
            window_end_ns=window_end_ns,
            relative_path=written.relative_path,
            content_sha256=written.content_sha256,
            raw_bytes=written.raw_bytes,
            stored_bytes=written.stored_bytes,
            request=request,
            http_status=http_status,
            created_at=created_at,
        )
        .on_conflict_do_nothing(index_elements=["relative_path"])
        .returning(MarketDataRawArtifact.artifact_id)
    )
    return (await session.execute(statement)).first() is not None


async def mark_raw_artifact_pruned(
    session: AsyncSession, artifact_id: uuid.UUID, *, now: datetime
) -> None:
    await session.execute(
        update(MarketDataRawArtifact)
        .where(MarketDataRawArtifact.artifact_id == artifact_id)
        .values(pruned_at=now)
    )


async def live_raw_artifacts(session: AsyncSession) -> list[MarketDataRawArtifact]:
    """The artifacts whose file has not been pruned, oldest first."""

    return list(
        (
            await session.execute(
                select(MarketDataRawArtifact)
                .where(MarketDataRawArtifact.pruned_at.is_(None))
                .order_by(MarketDataRawArtifact.created_at, MarketDataRawArtifact.relative_path)
            )
        )
        .scalars()
        .all()
    )


async def coverage_quality(
    session: AsyncSession,
    *,
    instrument_id: uuid.UUID,
    provider_id: str,
    feed_id: str,
    timeframe_seconds: int,
    adjustment_mode: str,
) -> str | None:
    """The quality label a series' coverage row carries, or None when it has none."""

    return (
        await session.execute(
            select(MarketDataCoverage.quality).where(
                MarketDataCoverage.instrument_id == instrument_id,
                MarketDataCoverage.provider_id == provider_id,
                MarketDataCoverage.feed_id == feed_id,
                MarketDataCoverage.data_kind == "bars",
                MarketDataCoverage.timeframe_seconds == timeframe_seconds,
                MarketDataCoverage.adjustment_mode == adjustment_mode,
            )
        )
    ).scalar_one_or_none()


async def set_coverage_quality(
    session: AsyncSession,
    *,
    instrument_id: uuid.UUID,
    provider_id: str,
    feed_id: str,
    timeframe_seconds: int,
    adjustment_mode: str,
    quality: str,
) -> None:
    await session.execute(
        update(MarketDataCoverage)
        .where(
            MarketDataCoverage.instrument_id == instrument_id,
            MarketDataCoverage.provider_id == provider_id,
            MarketDataCoverage.feed_id == feed_id,
            MarketDataCoverage.data_kind == "bars",
            MarketDataCoverage.timeframe_seconds == timeframe_seconds,
            MarketDataCoverage.adjustment_mode == adjustment_mode,
        )
        .values(quality=quality)
    )
