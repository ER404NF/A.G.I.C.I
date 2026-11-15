"""M0.37 Provider health checks — generic mechanism shared across adapters.

Extracted from `providers/alpaca/health.py` (the first adapter to need
one) once a second/third provider needed the same shape, following the
same pattern as `rate_limit.py`. The health probe itself must be a
minimal-cost request and must not spend a large fraction of any free
quota (M0.37) — callers supply their own cheapest-available `ping`.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel

HealthStatus = Literal["UP", "DEGRADED", "DOWN"]


class ProviderHealth(BaseModel):
    status: HealthStatus
    checked_at: datetime
    latency_ms: float | None = None
    last_success_at: datetime | None = None
    rate_limit_remaining: int | None = None
    freshness_seconds: int | None = None
    error: str | None = None


def check_health(
    *,
    ping: Callable[[], object],
    last_success_at: datetime | None = None,
    rate_limit_remaining: int | None = None,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> ProviderHealth:
    """Run a minimal-cost provider call and report its health.

    `ping` should be the cheapest possible call for that provider,
    supplied by the caller so this function has no direct HTTP
    dependency and is trivially unit-testable.
    """
    checked_at = now()
    started = clock()
    try:
        ping()
    except Exception as exc:  # noqa: BLE001 - health checks must not raise
        return ProviderHealth(
            status="DOWN",
            checked_at=checked_at,
            latency_ms=(clock() - started) * 1000.0,
            last_success_at=last_success_at,
            rate_limit_remaining=rate_limit_remaining,
            error=str(exc),
        )

    latency_ms = (clock() - started) * 1000.0
    status: HealthStatus = "UP"
    if rate_limit_remaining is not None and rate_limit_remaining <= 0:
        status = "DEGRADED"
    return ProviderHealth(
        status=status,
        checked_at=checked_at,
        latency_ms=latency_ms,
        last_success_at=checked_at,
        rate_limit_remaining=rate_limit_remaining,
    )
