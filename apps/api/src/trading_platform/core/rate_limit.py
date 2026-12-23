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

# How often ``InProcessRateLimiter.check`` looks for keys whose every attempt has left its window.
_SWEEP_INTERVAL = timedelta(minutes=1)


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
        # when a key's newest attempt leaves its window: from then on the key holds nothing
        self._expires: dict[str, datetime] = {}
        self._next_sweep: datetime | None = None
        self._lock = asyncio.Lock()

    def _forget_expired(self, now: datetime) -> None:
        """Drop keys whose every attempt has aged out (at most once per ``_SWEEP_INTERVAL``).

        Without this a key lives until ``reset`` names it, so a stream of one-off keys (a failed
        login for each new email address) would grow the table for as long as the process runs.
        A forgotten key answers exactly as an aged-out one does: allowed, with a full budget."""

        if self._next_sweep is not None and now < self._next_sweep:
            return
        self._next_sweep = now + _SWEEP_INTERVAL
        for key in [key for key, expires in self._expires.items() if expires <= now]:
            del self._expires[key]
            self._attempts.pop(key, None)

    async def check(self, key: str, rule: RateLimitRule) -> RateLimitDecision:
        async with self._lock:
            now = self._clock.now()
            self._forget_expired(now)
            window_start = now - rule.window
            attempts = self._attempts.setdefault(key, deque())

            while attempts and attempts[0] <= window_start:
                attempts.popleft()

            if len(attempts) >= rule.max_attempts:
                retry_after = attempts[0] + rule.window - now
                return RateLimitDecision(allowed=False, remaining=0, retry_after=retry_after)

            attempts.append(now)
            expires_at = now + rule.window
            # A caller should normally bind one rule to each key namespace. If it does not, cleanup
            # must still fail safe: a later shorter rule may not forget attempts that remain
            # relevant to an earlier longer window.
            self._expires[key] = max(self._expires.get(key, expires_at), expires_at)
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
            self._expires.pop(key, None)
