"""Generic token-bucket rate limiter, shared across provider adapters.

Source: spec/milestones/M00.md M0.40 (rate-limit coordinator). Each
provider adapter configures its own instance with its own safe
requests-per-X value (e.g. `providers/alpaca/rate_limit.py`,
`providers/sec/fair_access.py`); this module only implements the
mechanism.
"""

from __future__ import annotations

import time as _time
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta

from trading_platform.data_sources.errors import SafeProviderError


class TokenBucketRateLimiter:
    """A token bucket with an injectable clock, so it is deterministically testable."""

    def __init__(
        self,
        requests_per_minute: float,
        *,
        capacity: float | None = None,
        clock: Callable[[], float] = _time.monotonic,
    ) -> None:
        if requests_per_minute <= 0:
            raise ValueError("requests_per_minute must be > 0")
        self._rate_per_second = requests_per_minute / 60.0
        self._capacity = capacity if capacity is not None else requests_per_minute
        self._tokens = float(self._capacity)
        self._clock = clock
        self._last_refill = clock()

    def _refill(self) -> None:
        now = self._clock()
        elapsed = max(0.0, now - self._last_refill)
        self._last_refill = now
        self._tokens = min(self._capacity, self._tokens + elapsed * self._rate_per_second)

    def try_acquire(self, cost: float = 1.0) -> bool:
        """Non-blocking: consume ``cost`` tokens if available, else return False."""
        self._refill()
        if self._tokens >= cost:
            self._tokens -= cost
            return True
        return False

    def available(self) -> float:
        """Tokens that could be taken right now (what the rate-limit-remaining metric reports)."""
        self._refill()
        return self._tokens

    def seconds_until_available(self, cost: float = 1.0) -> float:
        """How long the caller would need to wait for ``cost`` tokens to be available."""
        self._refill()
        if self._tokens >= cost:
            return 0.0
        deficit = cost - self._tokens
        return deficit / self._rate_per_second


class QuotaExhausted(SafeProviderError):
    """A provider's daily request budget is spent (M0.46: wait for the reset, or use the cache)."""

    def __init__(self, provider: str, resets_at: datetime) -> None:
        self.provider = provider
        self.resets_at = resets_at
        super().__init__(
            f"{provider}: daily request budget is spent; resets at {resets_at.isoformat()}"
        )


class DailyRequestBudget:
    """Requests per UTC day (M0.40 ``daily_request_budget``). Every attempt spends one.

    The provider's own reset time is not documented for every source, so the day is the UTC day and
    the reset is the next UTC midnight; a budget set below the published limit leaves the margin.
    """

    def __init__(
        self, limit: int, *, provider: str = "", now: Callable[[], datetime] | None = None
    ) -> None:
        if limit <= 0:
            raise ValueError("limit must be > 0")
        self._limit = limit
        self.provider = provider
        self._now = now if now is not None else (lambda: datetime.now(UTC))
        self._day = self._now().date()
        self._spent = 0

    def _roll(self) -> None:
        today = self._now().date()
        if today != self._day:
            self._day = today
            self._spent = 0

    def try_spend(self, cost: int = 1) -> bool:
        self._roll()
        if self._spent + cost > self._limit:
            return False
        self._spent += cost
        return True

    def remaining(self) -> int:
        self._roll()
        return self._limit - self._spent

    def resets_at(self) -> datetime:
        self._roll()
        return datetime.combine(self._day + timedelta(days=1), time.min, tzinfo=UTC)
