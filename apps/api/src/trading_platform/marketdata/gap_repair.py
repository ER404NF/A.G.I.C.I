"""Repair of live-stream gaps through the provider's REST history (CLOSEOUT 04-04; M4.18, M4.21,
M4.85; ADR-0084).

The live manager records a ``WS_DISCONNECT`` gap when a stream drops and a ``SEQUENCE_GAP`` when
a sequence number skips. Nothing used to look at them again. M4.18 / M4.21 say what should happen:
fetch the window through REST, reconcile, and resolve the gap when it is eligible; never fabricate
what the provider does not have.

One gap, one repair (``repair_gap``):

1. the window is planned through the SAME planner the API's backfill uses (``plan_backfill``), so
   the provider and feed are the ones the resolver picks for that instrument, never a guess;
2. if nothing can be requested (no source, no adapter, no keys) the gap stays open and says why;
3. what still has to be fetched is fetched through ``run_backfill`` with the shared rate budget:
   the repair is one more caller of the provider, not a side door around its limits;
4. the gap is closed ONLY on evidence read back from the store and the planner: ``RESOLVED`` when
   the provider's history for the window holds bars (the counts are written on the row),
   ``UNRESOLVABLE`` when the provider answered the whole window and holds none,
   ``WAITING_PROVIDER_WINDOW`` when the newest part is withheld by the provider (Alpaca Basic: the
   latest 15 minutes). A failure that retrying can fix is raised so the job queue retries it;
   every other outcome is written on the row and the job ends.

Attempts are spaced by a backoff that doubles up to an hour (``next_attempt_after``), so a gap
that cannot be repaired is looked at less and less often, never in a loop.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.instruments.models import Instrument
from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.backfill import BackfillRequest, plan_missing, run_backfill
from trading_platform.marketdata.backfill_job import load_session_classifier
from trading_platform.marketdata.db_models import MarketDataGap
from trading_platform.marketdata.enums import GapReason, GapStatus
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.parquet_store import HistoricalBarStore
from trading_platform.marketdata.providers import registry
from trading_platform.marketdata.providers.contracts import MarketDataProvider
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.providers.limits import SOURCE_LIMITS, SourceLimits
from trading_platform.marketdata.ratelimit import Budget, RequestPriority
from trading_platform.marketdata.raw_artifacts import RawSink
from trading_platform.marketdata.service_wiring import make_query_service

GAP_REPAIR_JOB_TYPE = "market_data.gap_repair"
#: the gaps the live stream records (M4.49); other reasons have their own causes and fixes
REPAIRABLE_REASONS = (GapReason.WS_DISCONNECT.value, GapReason.SEQUENCE_GAP.value)
DEFAULT_TIMEFRAME_SECONDS = 60
BASE_BACKOFF_SECONDS = 300
MAX_BACKOFF_SECONDS = 3600
MAX_AUTOMATIC_ATTEMPTS = 10  # six and a quarter hours of backoff in all, then a human looks
#: job priorities (lower runs first): the queue's default is 100, a user backfill is 50
ACTIVE_CHART_PRIORITY = 40
BACKGROUND_PRIORITY = 100

ProviderFor = Callable[[BackfillRequest], Awaitable[MarketDataProvider | None]]


class RepairStatus(StrEnum):
    RESOLVED = "RESOLVED"
    UNRESOLVABLE = "UNRESOLVABLE"
    WAITING_PROVIDER_WINDOW = "WAITING_PROVIDER_WINDOW"
    BLOCKED = (
        "BLOCKED"  # nothing could be requested: no source, adapter or keys (the gap stays open)
    )
    STILL_OPEN = "STILL_OPEN"  # tried; the provider did not (yet) give what was needed
    NOT_REPAIRABLE = "NOT_REPAIRABLE"  # unknown, already final, or a reason repaired elsewhere


@dataclass
class RepairOutcome:
    gap_id: uuid.UUID
    status: RepairStatus
    detail: str = ""
    bars_found: int = 0
    bars_written: int = 0
    chunks_fetched: int = 0
    notes: list[str] = field(default_factory=list)

    def as_result(self) -> dict[str, Any]:
        return {
            "gap_id": str(self.gap_id),
            "status": self.status.value,
            "detail": self.detail,
            "bars_found": self.bars_found,
            "bars_written": self.bars_written,
            "chunks_fetched": self.chunks_fetched,
            "notes": self.notes,
        }


def next_attempt_after(attempts: int) -> timedelta:
    """The wait before attempt number ``attempts + 1``: 5 minutes, doubling, at most an hour."""

    return timedelta(
        seconds=min(BASE_BACKOFF_SECONDS * (2 ** max(0, attempts)), MAX_BACKOFF_SECONDS)
    )


def attempts_of(gap: MarketDataGap) -> int:
    value = (gap.details or {}).get("repair_attempts", 0)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def provider_attempts_of(gap: MarketDataGap) -> int:
    """Repairs that actually asked the provider. A repair that could not be requested at all (no
    keys, no source) does not count: it says nothing about whether the provider has the data."""

    value = (gap.details or {}).get("provider_attempts", 0)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def is_exhausted(gap: MarketDataGap) -> bool:
    """The automatic attempts are used up. The gap keeps its status (nothing is declared
    unresolvable without the provider saying so) and is reported; ``repair-gaps --gap`` retries."""

    return provider_attempts_of(gap) >= MAX_AUTOMATIC_ATTEMPTS


def is_due(gap: MarketDataGap, now: datetime) -> bool:
    """True when the gap should be looked at again: attempts remain and the backoff since the last
    one has passed (a never-attempted gap is due at once)."""

    if is_exhausted(gap):
        return False
    if gap.last_attempt_at is None:
        return True
    return now - gap.last_attempt_at >= next_attempt_after(attempts_of(gap))


def priority_for(has_demand: bool) -> int:
    """A gap on an instrument somebody is looking at is repaired ahead of background work."""

    return ACTIVE_CHART_PRIORITY if has_demand else BACKGROUND_PRIORITY


def request_priority_for(job_priority: int) -> RequestPriority:
    return (
        RequestPriority.ACTIVE_CHART_REPAIR
        if job_priority <= ACTIVE_CHART_PRIORITY
        else RequestPriority.BACKGROUND_COMPLETENESS
    )


def withheld_part(
    missing: Iterable[tuple[int, int]], limits: SourceLimits | None, now_ns: int
) -> list[tuple[int, int]]:
    """The part of ``missing`` that is newer than the provider's recent-history cut-off. That part
    will be served once time has passed (``WAITING_PROVIDER_WINDOW``); a missing part OLDER than
    what the provider serves (history start, intraday depth) never will."""

    minutes = limits.recent_history_restriction_minutes if limits is not None else None
    if not minutes:
        return []
    cutoff = now_ns - minutes * 60 * NS_PER_SECOND
    return [(max(start, cutoff), end) for start, end in missing if end > cutoff]


def window_of(gap: MarketDataGap) -> tuple[int, int, int]:
    """The gap's window aligned outward to whole buckets, and its timeframe in seconds."""

    timeframe = gap.timeframe_seconds if gap.timeframe_seconds > 0 else DEFAULT_TIMEFRAME_SECONDS
    span = timeframe * NS_PER_SECOND
    start = gap.start_ns - gap.start_ns % span
    end = gap.end_ns + (-gap.end_ns) % span
    return start, end, timeframe


async def default_provider_for(
    factory: async_sessionmaker[AsyncSession], request: BackfillRequest
) -> MarketDataProvider | None:
    """The registered adapter for the request's provider, with the stored calendar's session
    classifier where the provider needs one (the same construction the backfill worker uses)."""

    return registry.build_adapter(
        request.provider_id,
        session_classifier=await load_session_classifier(factory, request),
    )


async def _record(
    factory: async_sessionmaker[AsyncSession],
    gap_id: uuid.UUID,
    status: GapStatus,
    now: datetime,
    note: dict[str, Any],
) -> None:
    """Write the outcome on the gap: its new status, the attempt count and what was observed."""

    async with factory() as session:
        gap = await session.get(MarketDataGap, gap_id)
        if gap is None:
            return
        details = dict(gap.details or {})
        details["repair_attempts"] = attempts_of(gap) + 1
        if note.get("outcome") != "BLOCKED":
            details["provider_attempts"] = provider_attempts_of(gap) + 1
        details["repair"] = {**note, "at": now.isoformat()}
        gap.details = details
        if gap.status == GapStatus.RESOLVED.value:
            status = GapStatus.RESOLVED  # the ingest closed it while we fetched: never reopened
        await repo.set_gap_status(session, gap_id, status, now=now)
        await session.commit()


async def repair_gap(
    *,
    factory: async_sessionmaker[AsyncSession],
    bars_root: Path,
    provider_for: ProviderFor,
    gap_id: uuid.UUID,
    now: datetime,
    budget_for: Callable[[str], Budget | None] = lambda provider_id: None,
    priority: RequestPriority = RequestPriority.BACKGROUND_COMPLETENESS,
    disk_guard: Callable[[], str | None] | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    raw_sink: RawSink | None = None,
) -> RepairOutcome:
    store = HistoricalBarStore(bars_root)
    async with factory() as session:
        gap = await session.get(MarketDataGap, gap_id)
        if gap is None:
            return RepairOutcome(gap_id, RepairStatus.NOT_REPAIRABLE, "the gap does not exist")
        if gap.status in (GapStatus.RESOLVED.value, GapStatus.UNRESOLVABLE.value):
            return RepairOutcome(gap_id, RepairStatus.NOT_REPAIRABLE, f"already {gap.status}")
        if gap.reason not in REPAIRABLE_REASONS:
            return RepairOutcome(
                gap_id, RepairStatus.NOT_REPAIRABLE, f"{gap.reason} gaps are not repaired here"
            )
        instrument_id = gap.instrument_id
        start_ns, end_ns, timeframe = window_of(gap)
        # claim it: a second look (the CLI, another worker) sees a repair in progress
        await repo.set_gap_status(session, gap_id, GapStatus.REPAIRING, now=now)
        await session.commit()

    now_ns = int(now.timestamp()) * NS_PER_SECOND

    async def plan() -> Any:
        async with factory() as session:
            return await make_query_service(session, bars_root).plan_backfill(
                instrument_id,
                timeframe_seconds=timeframe,
                start_ns=start_ns,
                end_ns=end_ns,
                now_ns=now_ns,
            )

    async def blocked(reason: str) -> RepairOutcome:
        await _record(
            factory, gap_id, GapStatus.OPEN, now, {"outcome": "BLOCKED", "reason": reason}
        )
        return RepairOutcome(gap_id, RepairStatus.BLOCKED, reason)

    before = await plan()
    if before.request is None:
        return await blocked(before.unavailable_reason or "no market-data source is available")
    request: BackfillRequest = before.request
    why_not = registry.unavailable_reason(request.provider_id)
    if why_not is not None:
        return await blocked(why_not)

    outcome = RepairOutcome(gap_id, RepairStatus.STILL_OPEN, notes=list(before.notes))
    if before.missing:
        provider = await provider_for(request)
        if provider is None:  # never fetch without an adapter
            return await blocked(f"no adapter could be built for {request.provider_id}")
        try:
            async with factory() as session:
                # the gap row references the instrument, so it exists
                instrument = await session.get_one(Instrument, instrument_id)
            result = await run_backfill(
                factory=factory,
                store=store,
                provider=provider,
                request=request,
                provider_symbol=instrument.display_symbol,
                now=now,
                budget=budget_for(request.provider_id),
                priority=priority,
                sleep=sleep,
                disk_guard=disk_guard,
                raw_sink=raw_sink,
            )
        except ProviderError as exc:
            note = {"outcome": "ERROR", "category": exc.category.value, "reason": exc.safe_message}
            await _record(factory, gap_id, GapStatus.OPEN, now, note)
            if exc.retryable:
                raise  # the queue retries it with its own backoff
            outcome.detail = exc.safe_message
            if exc.category in (ProviderErrorCategory.AUTH, ProviderErrorCategory.ENTITLEMENT):
                outcome.status = RepairStatus.BLOCKED
            return outcome
        finally:
            close = getattr(provider, "aclose", None)
            if close is not None:
                await close()
        outcome.bars_written = result.bars_written
        outcome.chunks_fetched = result.chunks_fetched
        outcome.notes = list(dict.fromkeys([*outcome.notes, *result.notes]))
        if result.paused_reason:
            await _record(
                factory,
                gap_id,
                GapStatus.OPEN,
                now,
                {"outcome": "PAUSED", "reason": result.paused_reason},
            )
            outcome.detail = result.paused_reason
            return outcome

    # what is true now, read back from the store and the planner: never assumed from the fetch
    async with factory() as session:
        still_missing, _ = await plan_missing(session, request)
    after = await plan()
    outcome.notes = list(dict.fromkeys([*outcome.notes, *after.notes]))
    found = len(
        await asyncio.to_thread(
            store.read_bars,
            provider_id=request.provider_id,
            feed_id=request.feed_id,
            timeframe_seconds=timeframe,
            instrument_id=instrument_id,
            start_ns=start_ns,
            end_ns=end_ns,
            adjustment_mode=request.adjustment_mode,
        )
    )
    outcome.bars_found = found
    evidence = {
        "provider_id": request.provider_id,
        "feed_id": request.feed_id,
        "bars_found": found,
        "bars_written": outcome.bars_written,
    }
    if after.missing:
        # something fetchable is still missing: the fetch did not give it (kept open, tried again)
        outcome.detail = "part of the window is still missing after the fetch"
        await _record(
            factory,
            gap_id,
            GapStatus.OPEN,
            now,
            {"outcome": "STILL_OPEN", "reason": outcome.detail, **evidence},
        )
    elif withheld_part(still_missing, SOURCE_LIMITS.get(request.provider_id), now_ns):
        # nothing fetchable is missing, yet the newest part of the window is not covered: the
        # provider withholds its newest data (Alpaca Basic: the latest 15 minutes) - it WAITS
        outcome.status = RepairStatus.WAITING_PROVIDER_WINDOW
        outcome.detail = "; ".join(after.notes) or "part of the window is not fetchable yet"
        await _record(
            factory,
            gap_id,
            GapStatus.WAITING_PROVIDER_WINDOW,
            now,
            {"outcome": "WAITING_PROVIDER_WINDOW", "reason": outcome.detail, **evidence},
        )
    elif found > 0:
        outcome.status, outcome.detail = RepairStatus.RESOLVED, f"{found} bars from the provider"
        await _record(factory, gap_id, GapStatus.RESOLVED, now, {"outcome": "RESOLVED", **evidence})
    else:
        outcome.status = RepairStatus.UNRESOLVABLE
        outcome.detail = (
            "the provider cannot serve this window: " + "; ".join(after.notes)
            if still_missing
            else "the provider answered the whole window and holds no bars for it"
        )
        await _record(
            factory,
            gap_id,
            GapStatus.UNRESOLVABLE,
            now,
            {"outcome": "UNRESOLVABLE", "reason": outcome.detail, **evidence},
        )
    return outcome
