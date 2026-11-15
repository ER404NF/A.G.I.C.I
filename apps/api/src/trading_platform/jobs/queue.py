"""Job queue interface + PostgreSQL implementation (M1.15.1).

"Feature code depends on ``JobQueue``, not PostgreSQL internals": API
routes and future services take a ``JobQueue``; only this module's
``PostgresJobQueue`` knows about SQL. Worker-side operations (claim,
lease renewal, completion, recovery) are deliberately *not* on the
producer-facing protocol — they live on ``JobRepository`` and are used
by ``jobs/worker.py`` only.

The queue never commits: the caller's service layer owns the
transaction (M1.7.3), so e.g. an enqueue and its ``job.created`` audit
row commit atomically.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.core.clock import Clock
from trading_platform.db.models.job import Job
from trading_platform.jobs.repository import JobRepository

DEFAULT_PRIORITY = 100
DEFAULT_MAX_ATTEMPTS = 3


class JobQueue(Protocol):
    async def enqueue(
        self,
        job_type: str,
        payload: dict[str, Any],
        *,
        priority: int = DEFAULT_PRIORITY,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        idempotency_key: str | None = None,
        available_at: datetime | None = None,
    ) -> tuple[Job, bool]:
        """Returns ``(job, created)``; ``created`` is False when an
        existing job with the same ``(job_type, idempotency_key)`` was
        returned instead."""
        ...

    async def get(self, job_id: uuid.UUID) -> Job | None: ...

    async def cancel(self, job_id: uuid.UUID) -> bool:
        """Cancels a job that has not started; returns whether it did."""
        ...


class PostgresJobQueue:
    def __init__(self, session: AsyncSession, clock: Clock) -> None:
        self._repo = JobRepository(session)
        self._clock = clock

    async def enqueue(
        self,
        job_type: str,
        payload: dict[str, Any],
        *,
        priority: int = DEFAULT_PRIORITY,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        idempotency_key: str | None = None,
        available_at: datetime | None = None,
    ) -> tuple[Job, bool]:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        return await self._repo.insert_idempotent(
            job_type=job_type,
            payload=payload,
            priority=priority,
            max_attempts=max_attempts,
            available_at=available_at or self._clock.now(),
            idempotency_key=idempotency_key,
        )

    async def get(self, job_id: uuid.UUID) -> Job | None:
        return await self._repo.get(job_id)

    async def cancel(self, job_id: uuid.UUID) -> bool:
        return await self._repo.cancel_if_queued(job_id, self._clock.now())
