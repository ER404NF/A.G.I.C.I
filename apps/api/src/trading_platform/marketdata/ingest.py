"""Bar ingest pipeline (M4.88-M4.90).

``fetch -> normalize -> dedupe -> staged Parquet -> validate -> manifest publication -> coverage
update``. Providers are not involved here: an adapter hands over already-normalized
``MarketBar`` objects, and this module stores them.

Ordering is what makes it retry-safe:

1. the Parquet files are published first (atomic, content-addressed, so a retry re-creates the
   very same files);
2. ONE database transaction then registers the manifests, extends coverage, records gaps,
   resolves gaps the new bars fill, and closes the ingest run. A crash before it leaves orphan
   files that ``fsck`` reports; a crash inside it leaves nothing half-registered.

A failed ingest is recorded as a FAILED run in its own transaction and re-raised, so the
failure is visible without pretending the batch was stored.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.aggregation import AGGREGATION_VERSION
from trading_platform.marketdata.dedup import latest_bar_revisions
from trading_platform.marketdata.enums import AdjustmentMode, GapStatus
from trading_platform.marketdata.gaps import Explanation, detect_gaps
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar
from trading_platform.marketdata.parquet_store import (
    FileManifestEntry,
    FsckIssue,
    HistoricalBarStore,
    market_data_build_id,
)
from trading_platform.marketdata.session_memory import assert_storable

NORMALIZATION_VERSION = "1"
REVISION_POLICY = "highest-revision"

SeriesKey = tuple[uuid.UUID, str, str, int, AdjustmentMode]


@dataclass
class IngestRequest:
    """What was asked for. ``window`` is the range the provider was asked to answer: bars
    inside it that are absent are gaps (against ``expected_starts``), not merely missing."""

    window_start_ns: int | None = None
    window_end_ns: int | None = None
    expected_starts: Mapping[SeriesKey, Sequence[int]] | None = None
    explanations: Sequence[Explanation] = ()
    request_count: int = 1


@dataclass
class IngestResult:
    ingest_run_id: uuid.UUID
    bars_received: int
    bars_written: int
    files: list[FileManifestEntry] = field(default_factory=list)
    new_files: int = 0
    gaps_recorded: int = 0
    gaps_resolved: int = 0
    coverage: dict[SeriesKey, tuple[int, int]] = field(default_factory=dict)


def series_key(bar: MarketBar) -> SeriesKey:
    return (
        bar.instrument_id,
        bar.provider_id,
        bar.feed_id,
        bar.timeframe_seconds,
        bar.adjustment_mode,
    )


async def ingest_bars(
    factory: async_sessionmaker[AsyncSession],
    store: HistoricalBarStore,
    bars: Iterable[MarketBar],
    *,
    now: datetime,
    request: IngestRequest | None = None,
) -> IngestResult:
    request = request or IngestRequest()
    batch = list(bars)
    latest = list(latest_bar_revisions(batch).values())
    if not latest:
        raise ValueError("nothing to ingest")
    first = latest[0]
    assert_storable(first.provider_id)
    if len({(b.provider_id, b.feed_id) for b in latest}) != 1:
        raise ValueError("one ingest run stores one provider/feed; sources are never blended")

    async with factory() as session:
        run_id = await repo.start_ingest_run(
            session,
            provider_id=first.provider_id,
            feed_id=first.feed_id,
            data_kind="bars",
            normalization_version=NORMALIZATION_VERSION,
            now=now,
            requested_start_ns=request.window_start_ns,
            requested_end_ns=request.window_end_ns,
        )
        await session.commit()

    try:
        files = store.write_bars(latest)  # 1. publish files (idempotent)
        async with factory() as session:  # 2. one transaction for all metadata
            result = await _register(session, run_id, latest, files, request, now, len(batch))
            await repo.finish_ingest_run(
                session,
                run_id,
                now=datetime.now(UTC),
                ok=True,
                request_count=request.request_count,
                row_count=len(latest),
            )
            await session.commit()
        return result
    except Exception as exc:
        async with factory() as session:
            await repo.finish_ingest_run(
                session,
                run_id,
                now=datetime.now(UTC),
                ok=False,
                request_count=request.request_count,
                error_summary=f"{type(exc).__name__}: {exc}",
            )
            await session.commit()
        raise


async def _register(
    session: AsyncSession,
    run_id: uuid.UUID,
    bars: list[MarketBar],
    files: list[FileManifestEntry],
    request: IngestRequest,
    now: datetime,
    received: int,
) -> IngestResult:
    result = IngestResult(
        ingest_run_id=run_id, bars_received=received, bars_written=len(bars), files=files
    )
    by_series: dict[SeriesKey, list[MarketBar]] = defaultdict(list)
    for bar in bars:
        by_series[series_key(bar)].append(bar)

    for key, series in by_series.items():
        instrument_id, provider_id, feed_id, timeframe, adjustment = key
        series_files = [
            f
            for f in files
            if (f.provider_id, f.feed_id, f.timeframe_seconds) == (provider_id, feed_id, timeframe)
        ]
        build_id = market_data_build_id(
            provider_id=provider_id,
            feed_id=feed_id,
            file_hashes=[f.content_sha256 for f in series_files],
            normalization_version=NORMALIZATION_VERSION,
            adjustment_mode=adjustment,
            aggregation_version=AGGREGATION_VERSION,
            revision_policy=REVISION_POLICY,
        )
        result.new_files += await repo.register_files(session, series_files, build_id=build_id)

        span = timeframe * NS_PER_SECOND
        starts = sorted(b.bar_start_ns for b in series)
        window_start = request.window_start_ns if request.window_start_ns is not None else starts[0]
        window_end = (
            request.window_end_ns if request.window_end_ns is not None else starts[-1] + span
        )
        start_ns = min(window_start, starts[0])
        end_ns = max(window_end, starts[-1] + span)
        result.coverage[key] = await repo.extend_coverage(
            session,
            instrument_id=instrument_id,
            provider_id=provider_id,
            feed_id=feed_id,
            data_kind="bars",
            timeframe_seconds=timeframe,
            adjustment_mode=adjustment.value,
            start_ns=start_ns,
            end_ns=end_ns,
            quality=series[0].quality,
            verified_at=now,
        )

        present = set(starts)
        result.gaps_resolved += await _resolve_filled_gaps(session, key, present, span, now)
        expected = (request.expected_starts or {}).get(key)
        if expected is not None:
            in_window = [s for s in expected if start_ns <= s < end_ns]
            gaps = detect_gaps(in_window, present, timeframe, request.explanations)
            result.gaps_recorded += await repo.record_gaps(
                session,
                gaps,
                instrument_id=instrument_id,
                provider_id=provider_id,
                feed_id=feed_id,
                data_kind="bars",
                timeframe_seconds=timeframe,
                detected_at=now,
            )
    return result


async def _resolve_filled_gaps(
    session: AsyncSession, key: SeriesKey, present: set[int], span: int, now: datetime
) -> int:
    """A known gap is resolved once EVERY bucket of its window has a bar."""

    instrument_id, provider_id, feed_id, _, _ = key
    resolved = 0
    for gap in await repo.open_gaps(
        session,
        instrument_id=instrument_id,
        provider_id=provider_id,
        feed_id=feed_id,
        data_kind="bars",
    ):
        if gap.timeframe_seconds != key[3]:
            continue
        window = range(gap.start_ns, gap.end_ns, span)
        if window and all(start in present for start in window):
            await repo.set_gap_status(session, gap.gap_id, GapStatus.RESOLVED, now=now)
            resolved += 1
    return resolved


async def run_fsck(
    factory: async_sessionmaker[AsyncSession], store: HistoricalBarStore
) -> list[FsckIssue]:
    """Compare the Parquet tree with the ACTIVE manifest (M4.65)."""

    async with factory() as session:
        entries = await repo.active_manifest_entries(session)
    return store.fsck(entries)


@dataclass
class CompactionOutcome:
    partition: str
    merged_file: str
    superseded: int
    removed: int


async def compact_registered_partition(
    factory: async_sessionmaker[AsyncSession],
    store: HistoricalBarStore,
    directory: str,
    *,
    now: datetime,
) -> CompactionOutcome | None:
    """Crash-safe compaction (M4.64): publish the merged file, register it and supersede the
    old manifests in ONE transaction, and only then delete the old files. A crash before the
    commit leaves an unregistered merged file (``fsck`` reports it, a rerun reuses it); a crash
    after it leaves old files that ``fsck`` reports as unregistered and a rerun removes."""

    planned = store.plan_compaction(directory)
    if planned is None:
        return None
    entry, old = planned
    async with factory() as session:
        build_id = market_data_build_id(
            provider_id=entry.provider_id,
            feed_id=entry.feed_id,
            file_hashes=[entry.content_sha256],
            normalization_version=NORMALIZATION_VERSION,
            adjustment_mode=AdjustmentMode.RAW,
            aggregation_version=AGGREGATION_VERSION,
            revision_policy=REVISION_POLICY,
        )
        await repo.register_files(session, [entry], build_id=build_id)
        superseded = await repo.supersede_files(session, old, now=now)
        await session.commit()
    removed = store.remove_files(old)  # only after the replacement is active
    return CompactionOutcome(directory, entry.file_path, superseded, removed)
