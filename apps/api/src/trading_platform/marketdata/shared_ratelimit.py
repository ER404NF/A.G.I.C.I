"""One rate-limit budget shared by every process that calls a provider (CLOSEOUT 04-05; M4.85).

``ratelimit.RateLimitBudget`` is a sliding window in ONE process's memory. The worker, the API's
live runtime, a second worker and a manual CLI backfill each had their own, so together they could
send several times the provider's limit (Alpaca Basic: 200 requests a minute, the application's
own budget is 180) and a 429 seen by one process did not slow the others down. This budget lives
in PostgreSQL:

* every granted request is a row in ``provider_rate_events`` stamped with the DATABASE clock, so
  the processes need no synchronised clocks;
* a grant happens inside one transaction holding a per-provider advisory lock, so two processes
  can never both take the last slot;
* the window is the last ``window_seconds`` (60): older rows are deleted as they expire;
* a 429 (or a ``Retry-After``) writes ``provider_rate_blocks.blocked_until``, and EVERY caller of
  that provider waits it out together (M4.85: "central backoff, no retry storm");
* priorities (M4.85: P0 active-chart repair ... P3 background completeness) are honoured across
  processes by RESERVES: a lower-priority caller is granted a slot only while enough of the window
  stays free for the callers above it, so a burst of background work can never use the last slots
  an active-chart repair needs.

The interface is the one ``backfill.run_backfill`` already uses (``acquire``) plus
``note_rate_limited``.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.marketdata.db_models import ProviderRateBlock, ProviderRateEvent
from trading_platform.marketdata.lease import lease_key
from trading_platform.marketdata.providers.limits import SOURCE_LIMITS
from trading_platform.marketdata.ratelimit import RequestPriority

WINDOW_SECONDS = 60.0
APPLICATION_SHARE = 0.9  # M4.85: the application budget is below the documented limit (180 of 200)
MIN_WAIT_SECONDS = 0.05

#: the percentage of the window that must stay FREE after a request of this priority is granted
#: (whole percents and integer arithmetic: no float rounding decides a grant)
RESERVE_PERCENT: dict[RequestPriority, int] = {
    RequestPriority.ACTIVE_CHART_REPAIR: 0,
    RequestPriority.USER_BACKFILL: 5,
    RequestPriority.WATCHLIST_LATEST: 15,
    RequestPriority.BACKGROUND_COMPLETENESS: 30,
}


def per_minute_for(provider_id: str) -> int | None:
    """The application's budget for a provider: 90% of its documented historical limit, or None
    when no limit is recorded (then there is nothing to share and no budget is applied)."""

    limits = SOURCE_LIMITS.get(provider_id)
    if limits is None or limits.historical_requests_per_minute is None:
        return None
    return max(1, math.floor(limits.historical_requests_per_minute * APPLICATION_SHARE))


class SharedRateBudget:
    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        provider_id: str,
        per_minute: int,
        *,
        window_seconds: float = WINDOW_SECONDS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if per_minute < 1:
            raise ValueError("per_minute must be at least 1")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self._factory = factory
        self.provider_id = provider_id
        self._capacity = per_minute
        self._window = timedelta(seconds=window_seconds)
        self._sleep = sleep
        self._lock_key = lease_key(f"rate_budget:{provider_id}")

    @property
    def capacity(self) -> int:
        return self._capacity

    def reserve(self, priority: RequestPriority) -> int:
        """Slots that must stay free after a grant to ``priority``. Rounded DOWN: a tiny budget
        gets no reserve rather than one so large that nobody below the top could ever be served."""

        return self._capacity * RESERVE_PERCENT[priority] // 100

    def _largest_cost(self, priority: RequestPriority) -> int:
        return self._capacity - self.reserve(priority)

    # -- acquiring -----------------------------------------------------------------------------
    async def acquire(
        self, cost: int = 1, *, priority: RequestPriority = RequestPriority.WATCHLIST_LATEST
    ) -> None:
        """Wait until ``cost`` requests may be sent, then take them."""

        if cost < 1 or cost > self._largest_cost(priority):
            raise ValueError(
                f"cost must be between 1 and {self._largest_cost(priority)} for {priority.name}"
            )
        while True:
            wait = await self.try_acquire(cost, priority=priority)
            if wait <= 0:
                return
            await self._sleep(wait)

    async def try_acquire(
        self, cost: int = 1, *, priority: RequestPriority = RequestPriority.WATCHLIST_LATEST
    ) -> float:
        """One attempt: 0.0 when the requests were granted (and recorded), else the number of
        seconds after which asking again can succeed (a block, or the oldest request expiring)."""

        async with self._factory() as session, session.begin():
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:key)"), {"key": self._lock_key}
            )
            now = await self._now(session)
            await session.execute(
                delete(ProviderRateEvent).where(
                    ProviderRateEvent.provider_id == self.provider_id,
                    ProviderRateEvent.at <= now - self._window,
                )
            )
            blocked_until = (
                await session.execute(
                    select(ProviderRateBlock.blocked_until).where(
                        ProviderRateBlock.provider_id == self.provider_id
                    )
                )
            ).scalar_one_or_none()
            if blocked_until is not None and blocked_until > now:
                return max(MIN_WAIT_SECONDS, (blocked_until - now).total_seconds())
            used, oldest = (
                await session.execute(
                    select(
                        func.coalesce(func.sum(ProviderRateEvent.cost), 0),
                        func.min(ProviderRateEvent.at),
                    ).where(ProviderRateEvent.provider_id == self.provider_id)
                )
            ).one()
            if self._capacity - int(used) - cost >= self.reserve(priority):
                session.add(ProviderRateEvent(provider_id=self.provider_id, at=now, cost=cost))
                return 0.0
            if oldest is None:  # cannot happen (nothing used, yet no room): never spin
                return MIN_WAIT_SECONDS
            return max(MIN_WAIT_SECONDS, (oldest + self._window - now).total_seconds())

    # -- feedback from the provider ------------------------------------------------------------
    async def note_rate_limited(self, seconds: float) -> None:
        """A 429: nobody (in any process) sends anything to this provider for ``seconds``."""

        if seconds <= 0:
            return
        async with self._factory() as session, session.begin():
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:key)"), {"key": self._lock_key}
            )
            now = await self._now(session)
            until = now + timedelta(seconds=seconds)
            statement = insert(ProviderRateBlock).values(
                provider_id=self.provider_id, blocked_until=until, updated_at=now
            )
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=["provider_id"],
                    # never shorten a block another process set
                    set_={
                        "blocked_until": func.greatest(ProviderRateBlock.blocked_until, until),
                        "updated_at": now,
                    },
                )
            )

    async def observe_headers(
        self, headers: Mapping[str, str], *, wall_clock: Callable[[], float] | None = None
    ) -> None:
        """Honour ``Retry-After`` and an exhausted ``X-RateLimit-Remaining`` (with its reset), as
        the in-memory budget does."""

        import time

        lowered = {k.lower(): v for k, v in headers.items()}
        try:
            retry_after: float | None = float(lowered["retry-after"])
        except (KeyError, ValueError):
            retry_after = None
        if retry_after is not None and retry_after > 0:
            await self.note_rate_limited(retry_after)
            return
        try:
            remaining = int(lowered["x-ratelimit-remaining"])
            reset_epoch = float(lowered["x-ratelimit-reset"])
        except (KeyError, ValueError):
            return
        if remaining <= 0:
            now = (wall_clock or time.time)()
            await self.note_rate_limited(max(0.0, reset_epoch - now))

    # -- inspection ----------------------------------------------------------------------------
    async def remaining(self) -> int:
        async with self._factory() as session:
            now = await self._now(session)
            used = (
                await session.execute(
                    select(func.coalesce(func.sum(ProviderRateEvent.cost), 0)).where(
                        ProviderRateEvent.provider_id == self.provider_id,
                        ProviderRateEvent.at > now - self._window,
                    )
                )
            ).scalar_one()
        return self._capacity - int(used)

    @staticmethod
    async def _now(session: AsyncSession) -> datetime:
        return (await session.execute(text("SELECT clock_timestamp()"))).scalar_one()  # type: ignore[no-any-return]


def shared_budget_for(
    provider_id: str, factory: async_sessionmaker[AsyncSession]
) -> SharedRateBudget | None:
    """The shared budget of a provider, or None when no request limit is recorded for it."""

    per_minute = per_minute_for(provider_id)
    return SharedRateBudget(factory, provider_id, per_minute) if per_minute is not None else None
