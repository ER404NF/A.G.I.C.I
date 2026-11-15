"""Central rate-limit budget (M4.85).

One sliding-window budget per provider, shared by every caller, so a burst of watchlist
refreshes can never starve an active-chart gap repair and a 429 backs EVERYONE off together (no
retry storm). Priority is honoured only among callers that are actually waiting: a lower number
wins (P0 active-chart repair ... P3 background completeness). Time and sleeping are injected so
tests never really wait.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from enum import IntEnum
from typing import Protocol


class RequestPriority(IntEnum):
    ACTIVE_CHART_REPAIR = 0  # P0
    USER_BACKFILL = 1  # P1
    WATCHLIST_LATEST = 2  # P2
    BACKGROUND_COMPLETENESS = 3  # P3


WINDOW_SECONDS = 60.0
_TICK_SECONDS = 0.05
#: when a provider says "too many requests" without saying for how long: a cautious default, not a
#: provider fact
DEFAULT_RATE_LIMIT_PENALTY_SECONDS = 5.0


class Budget(Protocol):
    """What ``run_backfill`` asks of a rate budget. ``RateLimitBudget`` (one process's memory) and
    ``shared_ratelimit.SharedRateBudget`` (every process, in PostgreSQL) both satisfy it."""

    async def acquire(self, cost: int = 1, *, priority: RequestPriority = ...) -> None: ...

    async def note_rate_limited(self, seconds: float) -> None: ...


class RateLimitBudget:
    def __init__(
        self,
        per_minute: int,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if per_minute < 1:
            raise ValueError("per_minute must be at least 1")
        self._capacity = per_minute
        self._clock = clock
        self._sleep = sleep
        self._used: deque[tuple[float, int]] = deque()  # (time, cost)
        self._blocked_until = 0.0
        self._waiting: dict[int, int] = {}

    # -- state -------------------------------------------------------------------------------
    def _expire(self, now: float) -> None:
        while self._used and self._used[0][0] <= now - WINDOW_SECONDS:
            self._used.popleft()

    def remaining(self) -> int:
        self._expire(self._clock())
        return self._capacity - sum(cost for _, cost in self._used)

    def _wait_for(self, cost: int, now: float) -> float:
        """Seconds until ``cost`` fits (0 when it fits now)."""

        self._expire(now)
        wait = max(0.0, self._blocked_until - now)
        free = self._capacity - sum(c for _, c in self._used)
        if free >= cost:
            return wait
        needed = cost - free
        released = 0
        for stamp, used_cost in self._used:
            released += used_cost
            if released >= needed:
                return max(wait, stamp + WINDOW_SECONDS - now)
        return max(wait, WINDOW_SECONDS)  # unreachable when cost <= capacity

    # -- acquiring ---------------------------------------------------------------------------
    async def acquire(
        self, cost: int = 1, *, priority: RequestPriority = RequestPriority.WATCHLIST_LATEST
    ) -> None:
        if cost < 1 or cost > self._capacity:
            raise ValueError(f"cost must be between 1 and {self._capacity}")
        key = int(priority)
        self._waiting[key] = self._waiting.get(key, 0) + 1
        try:
            while True:
                now = self._clock()
                outranked = any(p < key and n > 0 for p, n in self._waiting.items())
                wait = self._wait_for(cost, now)
                if not outranked and wait <= 0:
                    self._used.append((now, cost))
                    return
                pause = _TICK_SECONDS if wait <= 0 else max(wait, _TICK_SECONDS)
                await self._sleep(pause)
        finally:
            self._waiting[key] -= 1

    # -- feedback from the provider ----------------------------------------------------------
    def penalize(self, seconds: float) -> None:
        """A 429 (or similar): nobody sends anything for ``seconds``."""

        if seconds > 0:
            self._blocked_until = max(self._blocked_until, self._clock() + seconds)

    async def note_rate_limited(self, seconds: float) -> None:
        self.penalize(seconds)

    def observe_headers(
        self, headers: Mapping[str, str], *, wall_clock: Callable[[], float] = time.time
    ) -> None:
        """Honour ``Retry-After`` and an exhausted ``X-RateLimit-Remaining`` (with its reset)."""

        lowered = {k.lower(): v for k, v in headers.items()}
        try:
            retry_after: float | None = float(lowered["retry-after"])
        except (KeyError, ValueError):
            retry_after = None
        if retry_after is not None and retry_after > 0:
            self.penalize(retry_after)
            return
        try:
            remaining = int(lowered["x-ratelimit-remaining"])
            reset_epoch = float(lowered["x-ratelimit-reset"])
        except (KeyError, ValueError):
            return
        if remaining <= 0:
            self.penalize(max(0.0, reset_epoch - wall_clock()))
