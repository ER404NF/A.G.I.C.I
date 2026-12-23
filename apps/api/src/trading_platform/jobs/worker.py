"""The background worker (M1.15.5, M1.40).

One process, one job at a time. Loop: recover expired leases, claim the
best available job, run its handler (renewing the lease while it runs),
record the outcome, repeat; sleep ``poll_interval_seconds`` when idle.

Shutdown (M1.40): ``stop`` is an ``asyncio.Event`` the CLI sets on
SIGINT/SIGTERM. Once set the worker claims no new job. A job already
running gets ``shutdown_grace_seconds`` to finish; if it does not, its
handler task is cancelled and the job is *released*: a retry-safe job
goes back to ``queued`` (without waiting for lease expiry), anything
else fails closed with ``INTERRUPTED`` for manual inspection — the same
"never duplicate side effects on uncertainty" rule as lease recovery
(M1.15.3).

Failure policy: an unknown ``job_type`` fails closed immediately
(``UNKNOWN_JOB_TYPE``); a handler exception is retried with exponential
backoff only if the handler is retry-safe and attempts remain. Error
messages stored on the job are the exception class + a truncated
message — never a traceback (the full traceback goes to the log).

All DB work uses short-lived sessions from ``session_factory`` — no
session is held open across a handler run.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.core.clock import Clock
from trading_platform.core.logging import LogEvent, bind_log_context, log_event
from trading_platform.db.models.job import Job
from trading_platform.jobs.handlers import HANDLERS, HandlerSpec, JobContext
from trading_platform.jobs.repository import JobRepository

logger = logging.getLogger(__name__)

UNKNOWN_JOB_TYPE_CODE = "UNKNOWN_JOB_TYPE"
HANDLER_ERROR_CODE = "HANDLER_ERROR"
INTERRUPTED_CODE = "INTERRUPTED"

_MAX_ERROR_MESSAGE_CHARS = 500
_MAX_BACKOFF_SECONDS = 60.0


def new_worker_id() -> str:
    """Stable for the life of the process (M1.15.5 step 4)."""

    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


@dataclass(frozen=True)
class WorkerConfig:
    poll_interval_seconds: float = 1.0
    lease_seconds: float = 60.0
    shutdown_grace_seconds: float = 10.0
    recovery_interval_seconds: float = 30.0

    def __post_init__(self) -> None:
        for name in (
            "poll_interval_seconds",
            "lease_seconds",
            "shutdown_grace_seconds",
            "recovery_interval_seconds",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")


def _safe_error_message(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return text[:_MAX_ERROR_MESSAGE_CHARS]


def backoff_seconds(attempt_count: int) -> float:
    """1s, 2s, 4s, ... capped — the delay before the *next* attempt
    after ``attempt_count`` attempts have run."""

    return float(min(2 ** max(attempt_count - 1, 0), _MAX_BACKOFF_SECONDS))


class Worker:
    def __init__(
        self,
        *,
        session_factory: Callable[[], AsyncSession],
        clock: Clock,
        config: WorkerConfig | None = None,
        handlers: Mapping[str, HandlerSpec] | None = None,
        worker_id: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock
        self._config = config or WorkerConfig()
        self._handlers = handlers if handlers is not None else HANDLERS
        self.worker_id = worker_id or new_worker_id()

    # -- public loop -----------------------------------------------------

    async def run(self, stop: asyncio.Event) -> None:
        log_event(
            logger, logging.INFO, "worker.started", "worker started", worker_id=self.worker_id
        )
        with bind_log_context(worker_id=self.worker_id):
            next_recovery = self._clock.now()
            while not stop.is_set():
                if self._clock.now() >= next_recovery:
                    await self.recover_expired()
                    next_recovery = self._clock.now() + timedelta(
                        seconds=self._config.recovery_interval_seconds
                    )
                processed = await self.run_once(stop)
                if processed:
                    continue  # more work may be waiting — don't sleep
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=self._config.poll_interval_seconds)
        log_event(
            logger, logging.INFO, "worker.stopped", "worker stopped", worker_id=self.worker_id
        )

    async def recover_expired(self) -> tuple[int, int]:
        retry_safe = {name for name, spec in self._handlers.items() if spec.retry_safe}
        async with self._session_factory() as session:
            requeued, failed = await JobRepository(session).recover_expired_leases(
                now=self._clock.now(), retry_safe_job_types=retry_safe
            )
            await session.commit()
        if requeued or failed:
            log_event(
                logger,
                logging.WARNING,
                LogEvent.JOB_REQUEUED,
                "recovered expired job leases",
                requeued=requeued,
                failed_closed=failed,
            )
        return requeued, failed

    async def run_once(self, stop: asyncio.Event | None = None) -> bool:
        """Claim and fully process at most one job. ``True`` if a job was
        claimed. Never raises for a job-level failure — those are
        recorded on the job."""

        stop = stop or asyncio.Event()
        job = await self._claim()
        if job is None:
            return False
        job_id, job_type, payload, attempt = (
            job.id,
            job.job_type,
            dict(job.payload),
            job.attempt_count,
        )
        with bind_log_context(job_id=str(job_id), worker_id=self.worker_id):
            log_event(logger, logging.INFO, LogEvent.JOB_CLAIMED, "job claimed", job_type=job_type)
            await self._process(job_id, job_type, payload, attempt, stop)
        return True

    # -- internals -------------------------------------------------------

    async def _claim(self) -> Job | None:
        async with self._session_factory() as session:
            job = await JobRepository(session).claim_next(
                worker_id=self.worker_id,
                now=self._clock.now(),
                lease_seconds=self._config.lease_seconds,
            )
            await session.commit()
            return job

    async def _process(
        self,
        job_id: uuid.UUID,
        job_type: str,
        payload: dict[str, Any],
        attempt: int,
        stop: asyncio.Event,
    ) -> None:
        spec = self._handlers.get(job_type)
        if spec is None:
            await self._finish_failed(
                job_id,
                UNKNOWN_JOB_TYPE_CODE,
                f"no handler registered for job type {job_type!r}",
                retry=False,
            )
            return

        context = JobContext(
            job_id=str(job_id),
            job_type=job_type,
            payload=payload,
            worker_id=self.worker_id,
            attempt=attempt,
        )

        async def _invoke() -> dict[str, Any]:
            return await spec.handler(context)

        handler_task: asyncio.Task[dict[str, Any]] = asyncio.create_task(_invoke())
        renew_task = asyncio.create_task(self._renew_loop(job_id))
        stop_task = asyncio.create_task(stop.wait())
        try:
            await asyncio.wait({handler_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)
            if not handler_task.done():
                # Shutdown requested mid-job: bounded grace, then release.
                await asyncio.wait({handler_task}, timeout=self._config.shutdown_grace_seconds)
                if not handler_task.done():
                    handler_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await handler_task
                    await self._release_interrupted(job_id, spec)
                    return
        finally:
            for task in (renew_task, stop_task):
                task.cancel()
            await asyncio.gather(renew_task, stop_task, return_exceptions=True)

        error = handler_task.exception()
        if error is not None:
            logger.error("job handler raised", exc_info=error)
            await self._finish_failed(
                job_id, HANDLER_ERROR_CODE, _safe_error_message(error), retry=spec.retry_safe
            )
            return

        await self._finish_succeeded(job_id, handler_task.result())

    async def _renew_loop(self, job_id: uuid.UUID) -> None:
        interval = self._config.lease_seconds / 3
        while True:
            await asyncio.sleep(interval)
            try:
                async with self._session_factory() as session:
                    renewed = await JobRepository(session).renew_lease(
                        job_id,
                        worker_id=self.worker_id,
                        lease_expires_at=self._clock.now()
                        + timedelta(seconds=self._config.lease_seconds),
                    )
                    await session.commit()
            except SQLAlchemyError:
                # A dropped connection must not end renewal for the rest of the job: the next tick
                # tries again, and the lease only lapses if the database stays away for all of it.
                logger.warning("lease renewal failed; will retry", exc_info=True)
                continue
            if not renewed:
                logger.warning("lease lost for running job")
                return

    async def _finish_succeeded(self, job_id: uuid.UUID, result: dict[str, Any]) -> None:
        async with self._session_factory() as session:
            recorded = await JobRepository(session).complete(
                job_id, worker_id=self.worker_id, result=result, now=self._clock.now()
            )
            await session.commit()
        if recorded:
            log_event(logger, logging.INFO, LogEvent.JOB_SUCCEEDED, "job succeeded")
        else:
            logger.warning("job result discarded: lease no longer held")

    async def _finish_failed(
        self, job_id: uuid.UUID, code: str, message: str, *, retry: bool
    ) -> None:
        async with self._session_factory() as session:
            repo = JobRepository(session)
            job = await repo.get(job_id)
            now = self._clock.now()
            retry_at = None
            if retry and job is not None and job.attempt_count < job.max_attempts:
                retry_at = now + timedelta(seconds=backoff_seconds(job.attempt_count))
            recorded = await repo.fail_or_retry(
                job_id,
                worker_id=self.worker_id,
                error_code=code,
                error_message=message,
                now=now,
                retry_at=retry_at,
            )
            await session.commit()
        if recorded:
            event = LogEvent.JOB_REQUEUED if retry_at else LogEvent.JOB_FAILED
            log_event(logger, logging.WARNING, event, "job failed", error_code=code)

    async def _release_interrupted(self, job_id: uuid.UUID, spec: HandlerSpec) -> None:
        """Shutdown policy: hand the job back immediately if re-running
        is safe, otherwise fail closed."""

        await self._finish_failed(
            job_id,
            INTERRUPTED_CODE,
            "worker shut down while the job was running",
            retry=spec.retry_safe,
        )
