"""Demand-driven historical backfill (M4.82-M4.86, M4.105-M4.106).

Three layers:

* pure planning: what is missing (coverage and open gaps), coalescing of overlapping requests,
  provider limits (newest-window restriction, intraday history depth) and a stable idempotency key;
* ``plan_missing``: the same, against the stored coverage/gaps of one series;
* ``run_backfill``: fetch each missing chunk through an adapter (rate-budgeted, retried), publish
  bars through ``ingest_bars`` and extend coverage. Re-running an equivalent request writes nothing
  twice (content-addressed files, idempotent registration), so the job is retry-safe.

Rules kept from the spec: never coalesce across provider, feed, adjustment, timeframe, session
policy or instrument; a provider answer with no bars for a bucket is recorded as coverage, never
synthesized; a gap whose whole window the provider answered but still lacks buckets becomes
``UNRESOLVABLE`` (the provider has nothing), it is not filled with invented bars.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.chunking import plan_chunks
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    GapStatus,
    MarketDataQuality,
    SessionPolicy,
)
from trading_platform.marketdata.ingest import IngestRequest, ingest_bars
from trading_platform.marketdata.models import NS_PER_SECOND, MarketBar
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers.contracts import (
    BarFetchRequest,
    BarFetchResult,
    MarketDataProvider,
)
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.providers.limits import SOURCE_LIMITS, SourceLimits
from trading_platform.marketdata.providers.retry import retry_provider_call
from trading_platform.marketdata.ratelimit import (
    DEFAULT_RATE_LIMIT_PENALTY_SECONDS,
    Budget,
    RequestPriority,
)
from trading_platform.marketdata.raw_artifacts import RawSink

BACKFILL_JOB_TYPE = "market_data.backfill"  # spec name MARKET_DATA_BACKFILL, in the queue's style
DATA_KIND = "bars"
DEFAULT_MAX_BARS_PER_REQUEST = 10_000  # used when the source declares no per-request limit
NS_PER_DAY = 86_400 * NS_PER_SECOND
DAILY_SECONDS = 86_400

Interval = tuple[int, int]  # [start_ns, end_ns)


# -- request ----------------------------------------------------------------------------------
@dataclass(frozen=True)
class BackfillRequest:
    instrument_id: uuid.UUID
    provider_id: str
    feed_id: str
    timeframe_seconds: int
    start_ns: int  # inclusive
    end_ns: int  # exclusive
    adjustment_mode: AdjustmentMode = AdjustmentMode.RAW
    session_policy: SessionPolicy = SessionPolicy.ALL_PROVIDER

    def __post_init__(self) -> None:
        if self.timeframe_seconds < 1:
            raise ValueError("timeframe_seconds must be positive")
        if not self.start_ns < self.end_ns:
            raise ValueError("a backfill range must be non-empty (start < end)")

    @property
    def series(self) -> tuple[Any, ...]:
        """Everything that must match for two requests to be the same series."""

        return (
            self.instrument_id,
            self.provider_id,
            self.feed_id,
            self.timeframe_seconds,
            self.adjustment_mode,
            self.session_policy,
        )

    def payload(self) -> dict[str, Any]:
        return {
            "instrument_id": str(self.instrument_id),
            "provider_id": self.provider_id,
            "feed_id": self.feed_id,
            "data_kind": "BAR",
            "timeframe_seconds": self.timeframe_seconds,
            "start_ns": self.start_ns,
            "end_ns": self.end_ns,
            "adjustment_mode": self.adjustment_mode.value,
            "session_policy": self.session_policy.value,
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> BackfillRequest:
        try:
            return cls(
                instrument_id=uuid.UUID(str(payload["instrument_id"])),
                provider_id=str(payload["provider_id"]),
                feed_id=str(payload["feed_id"]),
                timeframe_seconds=_integer(payload["timeframe_seconds"]),
                start_ns=_integer(payload["start_ns"]),
                end_ns=_integer(payload["end_ns"]),
                adjustment_mode=AdjustmentMode(payload.get("adjustment_mode", "RAW")),
                session_policy=SessionPolicy(payload.get("session_policy", "ALL_PROVIDER")),
            )
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError(f"invalid backfill payload: {exc}") from exc

    def idempotency_key(self) -> str:
        """Derived from EVERY semantic field: the same request is the same job."""

        canonical = json.dumps(self.payload(), sort_keys=True, separators=(",", ":"))
        return "backfill:" + hashlib.sha256(canonical.encode()).hexdigest()[:40]


def _integer(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise TypeError("expected an integer")
    return int(value)


# -- pure planning ----------------------------------------------------------------------------
def merge_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    """Sorted, with overlapping AND touching half-open intervals joined."""

    merged: list[Interval] = []
    for start, end in sorted(i for i in intervals if i[0] < i[1]):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def subtract_intervals(window: Interval, covered: Iterable[Interval]) -> list[Interval]:
    """The parts of ``window`` that no ``covered`` interval touches."""

    start, end = window
    result: list[Interval] = []
    cursor = start
    for c_start, c_end in merge_intervals(covered):
        if c_end <= cursor:
            continue
        if c_start >= end:
            break
        if c_start > cursor:
            result.append((cursor, min(c_start, end)))
        cursor = max(cursor, c_end)
        if cursor >= end:
            break
    if cursor < end:
        result.append((cursor, end))
    return result


def missing_intervals(
    window: Interval, covered: Iterable[Interval], open_gaps: Iterable[Interval] = ()
) -> list[Interval]:
    """What still has to be fetched: never-requested time plus known gaps inside the window."""

    start, end = window
    absent = subtract_intervals(window, covered)
    gap_parts = [(max(s, start), min(e, end)) for s, e in open_gaps if s < end and e > start]
    return merge_intervals([*absent, *gap_parts])


def coalesce_requests(requests: Iterable[BackfillRequest]) -> list[BackfillRequest]:
    """Overlapping or touching ranges of the SAME series become one request (Jan-Mar + Feb-Apr =
    Jan-Apr). Different provider, feed, adjustment, timeframe, session policy or instrument are
    never merged."""

    groups: dict[tuple[Any, ...], list[BackfillRequest]] = defaultdict(list)
    for request in requests:
        groups[request.series].append(request)
    out: list[BackfillRequest] = []
    for group in groups.values():
        template = group[0]
        for start, end in merge_intervals((r.start_ns, r.end_ns) for r in group):
            out.append(
                BackfillRequest(
                    template.instrument_id,
                    template.provider_id,
                    template.feed_id,
                    template.timeframe_seconds,
                    start,
                    end,
                    template.adjustment_mode,
                    template.session_policy,
                )
            )
    return sorted(out, key=lambda r: (str(r.instrument_id), r.provider_id, r.start_ns))


@dataclass(frozen=True)
class Clamped:
    interval: Interval | None
    notes: tuple[str, ...] = ()


def clamp_to_provider(
    interval: Interval, timeframe_seconds: int, limits: SourceLimits | None, now_ns: int
) -> Clamped:
    """Apply what the provider cannot serve: the newest window (a gap there WAITS, it is not
    fetched), intraday history depth (yfinance: 60 days) and the start of history."""

    if limits is None:
        return Clamped(interval)
    start, end = interval
    notes: list[str] = []
    if limits.recent_history_restriction_minutes:
        cutoff = now_ns - limits.recent_history_restriction_minutes * 60 * NS_PER_SECOND
        if end > cutoff:
            end = cutoff
            notes.append("newest window withheld by the provider: it waits, it is not fetched")
    if limits.intraday_history_days and timeframe_seconds < DAILY_SECONDS:
        oldest = now_ns - limits.intraday_history_days * NS_PER_DAY
        if start < oldest:
            start = oldest
            notes.append(f"intraday history is limited to {limits.intraday_history_days} days")
    if limits.history_start:
        first = date.fromisoformat(limits.history_start)
        first_ns = int(datetime(first.year, first.month, first.day, tzinfo=UTC).timestamp()) * (
            NS_PER_SECOND
        )
        if start < first_ns:
            start = first_ns
            notes.append(f"the provider has no history before {limits.history_start}")
    if not start < end:
        return Clamped(None, tuple(notes))
    return Clamped((start, end), tuple(notes))


# -- planning against stored coverage ---------------------------------------------------------
async def plan_missing(
    session: AsyncSession, request: BackfillRequest
) -> tuple[list[Interval], list[Interval]]:
    """``(missing, repairable_gap_windows)`` for one series. Gaps waiting on the provider window
    are not repairable yet and are left out."""

    covered = await repo.coverage_intervals(
        session,
        instrument_id=request.instrument_id,
        provider_id=request.provider_id,
        feed_id=request.feed_id,
        data_kind=DATA_KIND,
        timeframe_seconds=request.timeframe_seconds,
        adjustment_mode=request.adjustment_mode.value,
    )
    gaps = [
        (int(g.start_ns), int(g.end_ns))
        for g in await repo.open_gaps(
            session,
            instrument_id=request.instrument_id,
            provider_id=request.provider_id,
            feed_id=request.feed_id,
            data_kind=DATA_KIND,
        )
        if g.timeframe_seconds == request.timeframe_seconds and g.status == GapStatus.OPEN.value
    ]
    window = (request.start_ns, request.end_ns)
    return missing_intervals(window, covered, gaps), gaps


# -- execution --------------------------------------------------------------------------------
@dataclass
class BackfillResult:
    requested: Interval
    missing: list[Interval] = field(default_factory=list)
    chunks_fetched: int = 0
    bars_written: int = 0
    new_files: int = 0
    gaps_resolved: int = 0
    gaps_unresolvable: int = 0
    notes: list[str] = field(default_factory=list)
    paused_reason: str | None = None  # set when the disk guard stopped the run early (M4.145)

    def as_result(self) -> dict[str, Any]:
        return {
            "requested": [str(self.requested[0]), str(self.requested[1])],
            "missing": [[str(s), str(e)] for s, e in self.missing],
            "chunks_fetched": self.chunks_fetched,
            "bars_written": self.bars_written,
            "new_files": self.new_files,
            "gaps_resolved": self.gaps_resolved,
            "gaps_unresolvable": self.gaps_unresolvable,
            "notes": self.notes,
            "paused_reason": self.paused_reason,
        }


def _validated(
    chunk: Interval, request: BackfillRequest, bars: Sequence[MarketBar]
) -> list[MarketBar]:
    """A provider answer that does not belong to the requested series or window is a schema
    failure (quarantine), never quietly stored."""

    for bar in bars:
        if (
            bar.instrument_id != request.instrument_id
            or bar.provider_id != request.provider_id
            or bar.feed_id != request.feed_id
            or bar.timeframe_seconds != request.timeframe_seconds
            or bar.adjustment_mode is not request.adjustment_mode
            or not chunk[0] <= bar.bar_start_ns < chunk[1]
        ):
            raise ProviderError(
                request.provider_id,
                ProviderErrorCategory.SCHEMA,
                "provider returned a bar outside the requested series or window",
            )
    return list(bars)


async def run_backfill(
    *,
    factory: async_sessionmaker[AsyncSession],
    store: HistoricalBarStore,
    provider: MarketDataProvider,
    request: BackfillRequest,
    provider_symbol: str,
    now: datetime,
    budget: Budget | None = None,
    priority: RequestPriority = RequestPriority.USER_BACKFILL,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    disk_guard: Callable[[], str | None] | None = None,
    raw_sink: RawSink | None = None,
) -> BackfillResult:
    """Fetch and store what is missing for ``request``. Safe to run again after any failure.

    ``disk_guard`` (M4.145) is asked before EVERY provider request: a returned reason stops the run
    there - nothing further is fetched or written, the reason lands in ``paused_reason`` - and a
    later run resumes from whatever is still missing."""

    limits = SOURCE_LIMITS.get(request.provider_id)
    now_ns = int(now.timestamp()) * NS_PER_SECOND
    result = BackfillResult((request.start_ns, request.end_ns))
    async with factory() as session:
        missing, _ = await plan_missing(session, request)
    per_request = (
        limits.max_candles_per_request if limits else None
    ) or DEFAULT_MAX_BARS_PER_REQUEST

    answered: list[Interval] = []
    for interval in missing:
        if result.paused_reason is not None:
            break
        clamped = clamp_to_provider(interval, request.timeframe_seconds, limits, now_ns)
        result.notes.extend(n for n in clamped.notes if n not in result.notes)
        if clamped.interval is None:
            continue
        result.missing.append(clamped.interval)
        for chunk in plan_chunks(
            clamped.interval[0], clamped.interval[1], request.timeframe_seconds, per_request
        ):
            if disk_guard is not None:
                reason = await asyncio.to_thread(disk_guard)  # walks the tree: off the loop
                if reason is not None:
                    result.paused_reason = reason
                    result.notes.append(reason)
                    break
            window = (
                max(chunk.start_ns, clamped.interval[0]),
                min(chunk.end_ns, clamped.interval[1]),
            )
            fetch = BarFetchRequest(
                request.instrument_id,
                provider_symbol,
                request.timeframe_seconds,
                window[0],
                window[1],
                request.adjustment_mode,
            )
            retry_kwargs: dict[str, Any] = {} if sleep is None else {"sleep": sleep}

            async def call(f: BarFetchRequest = fetch) -> BarFetchResult:
                # every ATTEMPT draws from the budget, retries included (M4.85: no retry storm)
                if budget is not None:
                    await budget.acquire(1, priority=priority)
                try:
                    return await provider.fetch_bars(f)
                except ProviderError as exc:
                    if budget is not None and exc.category is ProviderErrorCategory.RATE_LIMIT:
                        # the provider said "slow down": EVERY caller of it waits, in every process
                        await budget.note_rate_limited(
                            exc.retry_after_seconds or DEFAULT_RATE_LIMIT_PENALTY_SECONDS
                        )
                    raise

            answer = await retry_provider_call(request.provider_id, call, **retry_kwargs)
            if answer.truncated:
                raise ProviderError(
                    request.provider_id,
                    ProviderErrorCategory.SCHEMA,
                    "adapter returned a truncated answer; it must page inside fetch_bars",
                )
            bars = _validated(window, request, answer.bars)
            result.chunks_fetched += 1
            if raw_sink is not None and answer.raw:
                try:
                    await raw_sink(answer.raw, request, window)
                except Exception as exc:  # noqa: BLE001 - a raw copy is forensic; the bars are the product
                    note = f"raw provider answer not stored: {type(exc).__name__}"
                    if note not in result.notes:
                        result.notes.append(note)
            if bars:
                ingested = await ingest_bars(
                    factory,
                    store,
                    bars,
                    now=now,
                    request=IngestRequest(
                        window_start_ns=window[0],
                        window_end_ns=window[1],
                        request_count=answer.request_count,
                    ),
                )
                result.bars_written += ingested.bars_written
                result.new_files += ingested.new_files
                result.gaps_resolved += ingested.gaps_resolved
            else:
                await _record_empty_answer(factory, request, window, now, limits)
            answered.append(window)
    result.gaps_unresolvable += await _close_answered_gaps(factory, request, answered, now)
    return result


async def _record_empty_answer(
    factory: async_sessionmaker[AsyncSession],
    request: BackfillRequest,
    window: Interval,
    now: datetime,
    limits: SourceLimits | None,
) -> None:
    """The provider answered and has NO bars for the window (holiday, halted, not listed): that
    is coverage (we asked), and no bar is invented."""

    async with factory() as session:
        await repo.extend_coverage(
            session,
            instrument_id=request.instrument_id,
            provider_id=request.provider_id,
            feed_id=request.feed_id,
            data_kind=DATA_KIND,
            timeframe_seconds=request.timeframe_seconds,
            adjustment_mode=request.adjustment_mode.value,
            start_ns=window[0],
            end_ns=window[1],
            quality=limits.quality if limits else MarketDataQuality.UNKNOWN,
            verified_at=now,
        )
        await session.commit()


async def _close_answered_gaps(
    factory: async_sessionmaker[AsyncSession],
    request: BackfillRequest,
    answered: Sequence[Interval],
    now: datetime,
) -> int:
    """An open gap wholly inside what the provider answered, and still not filled, is something
    the provider does not have: ``UNRESOLVABLE`` (never faked)."""

    if not answered:
        return 0
    merged = merge_intervals(answered)
    closed = 0
    async with factory() as session:
        for gap in await repo.open_gaps(
            session,
            instrument_id=request.instrument_id,
            provider_id=request.provider_id,
            feed_id=request.feed_id,
            data_kind=DATA_KIND,
        ):
            if gap.timeframe_seconds != request.timeframe_seconds:
                continue
            if gap.status != GapStatus.OPEN.value:
                continue
            if any(s <= gap.start_ns and gap.end_ns <= e for s, e in merged):
                await repo.set_gap_status(session, gap.gap_id, GapStatus.UNRESOLVABLE, now=now)
                closed += 1
        await session.commit()
    return closed
