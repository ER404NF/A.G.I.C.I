"""Twelve Data Basic credit-budget tracker (M0.17, M0.40).

M0.40's example configuration:

    TwelveData:
      type: credit_budget
      credits_per_minute: 8
      credits_per_day: 800
      reserve_daily_credits: 80
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from trading_platform.data_sources.rate_limit import TokenBucketRateLimiter

DEFAULT_CREDITS_PER_MINUTE = 8
DEFAULT_CREDITS_PER_DAY = 800
DEFAULT_RESERVE_DAILY_CREDITS = 80

ProviderStatus = Literal["UP", "DEGRADED_QUOTA"]


class TwelveDataCreditBudget:
    """Tracks Twelve Data's per-minute and per-day credit quotas.

    Per M0.17's required behavior, once `remaining_daily_credits` drops
    below the reserve threshold the provider is `DEGRADED_QUOTA` and only
    critical spends are allowed through — never silently spend the same
    way regardless of remaining quota.
    """

    def __init__(
        self,
        *,
        credits_per_minute: int = DEFAULT_CREDITS_PER_MINUTE,
        credits_per_day: int = DEFAULT_CREDITS_PER_DAY,
        reserve_daily_credits: int = DEFAULT_RESERVE_DAILY_CREDITS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if reserve_daily_credits >= credits_per_day:
            raise ValueError("reserve_daily_credits must be less than credits_per_day")
        self._daily_remaining = credits_per_day
        self._reserve_daily_credits = reserve_daily_credits
        kwargs: dict[str, Any] = {"capacity": credits_per_minute}
        if clock is not None:
            kwargs["clock"] = clock
        self._per_minute_limiter = TokenBucketRateLimiter(credits_per_minute * 60, **kwargs)

    @property
    def remaining_daily_credits(self) -> int:
        return self._daily_remaining

    @property
    def status(self) -> ProviderStatus:
        return "DEGRADED_QUOTA" if self._daily_remaining < self._reserve_daily_credits else "UP"

    def try_spend(self, cost: int = 1, *, critical: bool = False) -> bool:
        """Attempt to spend `cost` credits; returns False without spending anything on failure."""
        if self.status == "DEGRADED_QUOTA" and not critical:
            return False
        if self._daily_remaining < cost:
            return False
        if not self._per_minute_limiter.try_acquire(cost):
            return False
        self._daily_remaining -= cost
        return True
