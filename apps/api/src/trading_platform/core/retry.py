"""Generic retry policy (M1.42) — explicit policy required, never a
blind wrap-every-exception helper.

Source: spec/milestones/M01.md, M1.42 (Retries -- foundational
policy). The spec's own decision matrix (idempotent GET: yes, bounded;
broker order submit: never blind retry; login: no blind retry; ...) is
enforced by each call site choosing its own narrow, explicit
``RetryPolicy`` — this module has no default policy and no
"retry on any exception" mode.

Distinct from ``data_sources/retry.py`` (M0.39), which is a
provider-adapter-specific retry mechanism. This module is the
provider-neutral, application-wide primitive other M1+ call sites
(DB-transient-read retries, background-job retry scheduling, etc.)
are expected to use.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class RetryPolicy:
    """An explicit, per-call-site retry policy.

    There is no default instance exported from this module on
    purpose: M1.42 requires "an explicit policy rather than wrapping
    every exception," so every caller must name its own bounds and
    exactly which exceptions are safe to retry.
    """

    max_attempts: int
    base_delay_seconds: float
    max_delay_seconds: float
    retryable_exceptions: tuple[type[BaseException], ...]
    jitter: bool = True

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.base_delay_seconds <= 0:
            raise ValueError("base_delay_seconds must be positive")
        if self.max_delay_seconds < self.base_delay_seconds:
            raise ValueError("max_delay_seconds must be >= base_delay_seconds")
        if not self.retryable_exceptions:
            raise ValueError(
                "retryable_exceptions must be explicit and non-empty — a "
                "policy that retries everything is exactly what M1.42 forbids"
            )

    def delay_for_attempt(self, attempt: int, *, rng: random.Random | None = None) -> float:
        """Exponential backoff (M1.42: "exponential backoff + jitter"),
        capped at ``max_delay_seconds``. ``attempt`` is 1-indexed: the
        delay computed after the 1st failed attempt uses ``attempt=1``.
        """

        exponential = self.base_delay_seconds * (2 ** (attempt - 1))
        capped = min(exponential, self.max_delay_seconds)
        if not self.jitter:
            return capped
        chooser = rng or random
        return chooser.uniform(0, capped)


async def retry[T](
    operation: Callable[[], Awaitable[T]],
    policy: RetryPolicy,
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    rng: random.Random | None = None,
) -> T:
    """Call ``operation()`` up to ``policy.max_attempts`` times.

    Only exceptions in ``policy.retryable_exceptions`` are retried;
    anything else propagates on the first attempt. This is what makes
    "broker order submit: never blind retry" or "authentication login:
    no blind retry" (M1.42) safe defaults — a caller for those
    operations simply passes a policy whose ``retryable_exceptions``
    doesn't include the errors those operations can raise, and this
    generic helper never second-guesses that choice.
    """

    attempt = 1
    while True:
        try:
            return await operation()
        except policy.retryable_exceptions:
            if attempt >= policy.max_attempts:
                raise
            await sleep(policy.delay_for_attempt(attempt, rng=rng))
            attempt += 1
