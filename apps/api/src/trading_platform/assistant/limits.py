"""Per-user limits on assistant runs (M10.60): even a free hosted endpoint needs resource control.

Two limits, both per signed-in user and both in this process: how many runs may be in flight at
once, and how many may START in a sliding window. A run that is refused costs nothing and says how
long to wait. A lease is released when the run ends, however it ends; a lease whose run was never
released (a client that vanished before the first byte) expires on its own a little after the turn's
own time bound, so a leak cannot lock a user out for good.

Tool calls per turn and tokens per turn are bounded where they are spent (``LoopGuard``, the turn
timeout and the tools' own result caps).
"""

from __future__ import annotations

import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

MAX_CONCURRENT_RUNS = 2
MAX_RUNS_PER_WINDOW = 20
WINDOW_SECONDS = 60.0
LEASE_SECONDS = 150.0  # the 120 s turn bound plus a margin


class RunLimitExceeded(Exception):
    """A user may not start another run right now."""

    def __init__(self, reason: str, retry_after_seconds: float) -> None:
        super().__init__(reason)
        self.reason = reason
        self.retry_after_seconds = max(1.0, retry_after_seconds)


class Lease:
    """One run's place under the limits. ``release`` may be called any number of times."""

    def __init__(self, limiter: RunLimiter, user_id: uuid.UUID, expires: float) -> None:
        self._limiter = limiter
        self.user_id = user_id
        self.expires = expires

    def release(self) -> None:
        self._limiter._forget(self)


@dataclass
class RunLimiter:
    max_concurrent: int = MAX_CONCURRENT_RUNS
    max_per_window: int = MAX_RUNS_PER_WINDOW
    window_seconds: float = WINDOW_SECONDS
    lease_seconds: float = LEASE_SECONDS
    clock: Callable[[], float] = time.monotonic
    _active: dict[uuid.UUID, list[Lease]] = field(default_factory=dict)
    _starts: dict[uuid.UUID, deque[float]] = field(default_factory=dict)

    def acquire(self, user_id: uuid.UUID) -> Lease:
        now = self.clock()
        leases = [lease for lease in self._active.get(user_id, []) if lease.expires > now]
        starts = self._starts.setdefault(user_id, deque())
        while starts and starts[0] <= now - self.window_seconds:
            starts.popleft()
        if len(leases) >= self.max_concurrent:
            soonest = min(lease.expires for lease in leases)
            raise RunLimitExceeded("too many assistant runs are in progress", soonest - now)
        if len(starts) >= self.max_per_window:
            raise RunLimitExceeded(
                "too many assistant requests in a short time", starts[0] + self.window_seconds - now
            )
        lease = Lease(self, user_id, now + self.lease_seconds)
        leases.append(lease)
        self._active[user_id] = leases
        starts.append(now)
        return lease

    def _forget(self, lease: Lease) -> None:
        remaining = [x for x in self._active.get(lease.user_id, []) if x is not lease]
        if remaining:
            self._active[lease.user_id] = remaining
        else:
            self._active.pop(lease.user_id, None)

    def in_progress(self, user_id: uuid.UUID) -> int:
        now = self.clock()
        return sum(1 for lease in self._active.get(user_id, []) if lease.expires > now)
