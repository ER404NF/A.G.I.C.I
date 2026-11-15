"""Rate limiting foundation (M1.22).

Source: spec/milestones/M01.md, M1.22 (Rate limiting foundation). Login
and other sensitive endpoints need local abuse resistance even for a
private, single-user system.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from trading_platform.core.clock import Clock


@dataclass(frozen=True)
class RateLimitRule:
    max_attempts: int
    window: timedelta

    def __post_init__(self) -> None:
        if self.max_attempts <= 0:
            raise ValueError("max_attempts must be positive")
        if self.window <= timedelta(0):
            raise ValueError("window must be a positive duration")


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    remaining: int
    retry_after: timedelta | None = None


# Spec's own initial development rule example (M1.22): "5 failed login
# attempts / 5 minutes per normalized account + coarse client key".
# A project default, not a hardcoded limit — callers may pass any rule.
DEFAULT_LOGIN_RATE_LIMIT_RULE = RateLimitRule(max_attempts=5, window=timedelta(minutes=5))


class RateLimiter(Protocol):
    async def check(self, key: str, rule: RateLimitRule) -> RateLimitDecision: ...


class InProcessRateLimiter:
    """Sliding-window limiter, in-memory, single process only (M1.22).

    Explicit limitations, per the spec's own instruction that an M1
    in-process limiter's limitations "must be explicit": state lives
    only in this process's memory — it is lost on restart and not
    shared across multiple API processes. Acceptable for M1 tests and
    a single-process deployment; replace with a shared store (e.g.
    PostgreSQL-backed) before multi-process/public deployment.

    Never permanently locks an account: attempts outside the sliding
    window age out on their own, so a legitimate user is never denied
    indefinitely by an attacker's earlier failed attempts (M1.22: "do
    not permanently lock an account solely based on attacker-controlled
    failed attempts").

    Takes a ``Clock`` dependency (M1.16.1) rather than calling
    ``datetime.now()`` directly, so rate-limit windows are testable
    deterministically.
    """

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._attempts: dict[str, deque[datetime]] = {}
        self._lock = asyncio.Lock()

    async def check(self, key: str, rule: RateLimitRule) -> RateLimitDecision:
        async with self._lock:
            now = self._clock.now()
            window_start = now - rule.window
            attempts = self._attempts.setdefault(key, deque())

            while attempts and attempts[0] <= window_start:
                attempts.popleft()

            if len(attempts) >= rule.max_attempts:
                retry_after = attempts[0] + rule.window - now
                return RateLimitDecision(allowed=False, remaining=0, retry_after=retry_after)

            attempts.append(now)
            return RateLimitDecision(allowed=True, remaining=rule.max_attempts - len(attempts))

    async def peek(self, key: str, rule: RateLimitRule) -> RateLimitDecision:
        """Read-only view of ``key``'s window: would a further attempt be
        allowed right now? Records nothing — used to refuse a login
        *before* verifying a password once the failure budget is
        spent, without the check itself consuming budget."""

        async with self._lock:
            now = self._clock.now()
            window_start = now - rule.window
            attempts = self._attempts.get(key)
            if attempts is None:
                return RateLimitDecision(allowed=True, remaining=rule.max_attempts)

            while attempts and attempts[0] <= window_start:
                attempts.popleft()

            if len(attempts) >= rule.max_attempts:
                retry_after = attempts[0] + rule.window - now
                return RateLimitDecision(allowed=False, remaining=0, retry_after=retry_after)
            return RateLimitDecision(allowed=True, remaining=rule.max_attempts - len(attempts))

    async def reset(self, key: str) -> None:
        """Forget ``key``'s recorded attempts (e.g. after a successful login)."""

        async with self._lock:
            self._attempts.pop(key, None)
