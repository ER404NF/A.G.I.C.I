"""Clock abstraction (M1.16.1) — domain logic depends on a clock, never
on ``datetime.now()`` directly, so backtests and time-based risk rules
can run deterministically against a fixed instant.

Source: spec/milestones/M01.md, M1.16.1 (Clock abstraction) and M1.16.2
(UTC storage — every ``Clock`` here only ever produces/accepts
timezone-aware UTC datetimes; naive datetimes are rejected, not
silently assumed to be UTC).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    """The real clock — timezone-aware, UTC, backed by ``datetime.now()``."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class FrozenClock:
    """A fixed clock for deterministic tests and backtests (M1.16.1)."""

    def __init__(self, fixed: datetime) -> None:
        _require_utc_aware(fixed)
        self._fixed = fixed

    def now(self) -> datetime:
        return self._fixed

    def set(self, instant: datetime) -> None:
        _require_utc_aware(instant)
        self._fixed = instant

    def advance(self, delta: timedelta) -> None:
        self._fixed = self._fixed + delta


def _require_utc_aware(value: datetime) -> None:
    if value.tzinfo is None:
        raise ValueError(
            "naive datetimes are never allowed (M1.16.2 UTC storage) — "
            "pass a timezone-aware datetime"
        )
