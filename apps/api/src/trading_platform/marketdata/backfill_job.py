"""``market_data.backfill`` job handler (M4.83).

Payload = ``BackfillRequest.payload()``. The handler is retry-safe: fetching is read-only and
storage is content-addressed and idempotent, so a crashed or interrupted run is simply run again
and only the still-missing part is fetched.

A provider with no registered adapter FAILS the job with a plain reason instead of guessing; the
provider named in a payload is only ever looked up in the static registry.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.core.config import get_settings
from trading_platform.db.engine import create_database_engine
from trading_platform.db.session import create_session_factory
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata.backfill import DAILY_SECONDS, BackfillRequest, run_backfill
from trading_platform.marketdata.calendar import US_EQUITY_GROUP
from trading_platform.marketdata.disk import backfill_pause_reason
from trading_platform.marketdata.enums import SessionKind
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.parquet_store import BARS_SUBPATH, HistoricalBarStore
from trading_platform.marketdata.providers import registry
from trading_platform.marketdata.providers.contracts import MarketDataProvider
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory
from trading_platform.marketdata.ratelimit import Budget, RequestPriority
from trading_platform.marketdata.raw_artifacts import RAW_SUBPATH, RawSink, make_raw_sink
from trading_platform.marketdata.repository import load_calendar
from trading_platform.marketdata.shared_ratelimit import shared_budget_for

if TYPE_CHECKING:
    from trading_platform.jobs.handlers import JobContext


class BackfillJobError(Exception):
    """A backfill job cannot run; the message is safe to show (no secrets, no raw payloads)."""


async def execute_backfill_job(
    payload: dict[str, Any],
    *,
    factory: async_sessionmaker[AsyncSession],
    store: HistoricalBarStore,
    provider: MarketDataProvider | None,
    now: datetime,
    budget: Budget | None = None,
    disk_guard: Callable[[], str | None] | None = None,
    raw_sink: RawSink | None = None,
) -> dict[str, Any]:
    request = BackfillRequest.from_payload(payload)
    if provider is None:
        raise ProviderError(
            request.provider_id,
            ProviderErrorCategory.INVALID_REQUEST,
            "no adapter is configured for this provider in this build",
        )
    async with factory() as session:
        instrument = await session.get(Instrument, request.instrument_id)
    if instrument is None:
        raise BackfillJobError("the instrument does not exist")
    result = await run_backfill(
        factory=factory,
        store=store,
        provider=provider,
        request=request,
        provider_symbol=instrument.display_symbol,
        now=now,
        budget=budget,
        priority=RequestPriority.USER_BACKFILL,
        disk_guard=disk_guard,
        raw_sink=raw_sink,
    )
    return result.as_result()


# Providers whose intraday bars carry no session label of their own: the stored exchange calendar
# of this venue group gives each bar its session (M4.11). Crypto needs none (always open).
CALENDAR_VENUE_GROUPS = {"alpaca": US_EQUITY_GROUP}
# A session is stored under its LOCAL date, a request is in UTC: an after-market session dated
# Thursday ends at 01:00 UTC on Friday, so a day of calendar is loaded on each side of the range.
CALENDAR_MARGIN = timedelta(days=1)


async def load_session_classifier(
    factory: async_sessionmaker[AsyncSession], request: BackfillRequest
) -> Callable[[int], SessionKind] | None:
    """The stored calendar's classifier for a request that needs one, else None.

    None also means "no calendar rows are stored for these dates": the adapter then labels the bars
    UNKNOWN and says so in its warnings, rather than guessing a session from the clock.
    """

    group = CALENDAR_VENUE_GROUPS.get(request.provider_id)
    if group is None or request.timeframe_seconds >= DAILY_SECONDS:
        return None
    first = datetime.fromtimestamp(request.start_ns / NS_PER_SECOND, UTC).date() - CALENDAR_MARGIN
    last = datetime.fromtimestamp(request.end_ns / NS_PER_SECOND, UTC).date() + CALENDAR_MARGIN
    async with factory() as session:
        calendar = await load_calendar(session, group, first, last)
    return calendar.session_classifier() if calendar.has_rows else None


async def handle(context: JobContext) -> dict[str, Any]:
    settings = get_settings()
    engine = create_database_engine(settings)
    provider: MarketDataProvider | None = None
    try:
        factory = create_session_factory(engine)
        request = BackfillRequest.from_payload(context.payload)
        bars_root = settings.data.root.joinpath(*BARS_SUBPATH)
        provider = registry.build_adapter(
            request.provider_id,
            session_classifier=await load_session_classifier(factory, request),
        )
        return await execute_backfill_job(
            dict(context.payload),
            factory=factory,
            store=HistoricalBarStore(bars_root),
            provider=provider,
            now=datetime.now(UTC),
            # one budget per provider across the worker, the API and the CLI (M4.85, ADR-0083)
            budget=shared_budget_for(request.provider_id, factory),
            disk_guard=lambda: backfill_pause_reason(bars_root, settings.market_data_max_local_gb),
            raw_sink=make_raw_sink(
                factory, settings.data.root.joinpath(*RAW_SUBPATH), now=datetime.now(UTC)
            ),
        )
    finally:
        close = getattr(provider, "aclose", None)
        if close is not None:
            await close()
        await engine.dispose()
