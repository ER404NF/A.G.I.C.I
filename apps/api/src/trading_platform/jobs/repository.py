"""PostgreSQL persistence for the job queue (M1.15.2, M1.15.3).

Repositories never commit (M1.7.3) — the caller (queue/worker) owns
the transaction. Every state change that a *worker* makes is guarded on
``lease_owner``: a worker whose lease was lost (expired and recovered,
or requeued elsewhere) cannot overwrite the job's outcome — the guarded
``UPDATE`` simply matches zero rows and the caller sees ``False``.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Numeric, and_, case, cast, func, not_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.db.models.job import Job
from trading_platform.jobs.schemas import JobStatus

LEASE_EXPIRED_CODE = "LEASE_EXPIRED"
LEASE_EXPIRED_UNSAFE_CODE = "LEASE_EXPIRED_UNSAFE"

#: Jobs the Rust worker may own (ADR-0097, slice 2.7c). The provider rule is necessary but
#: ``_rust_owned`` also requires the typed, bounded M4.83 payload emitted by
#: ``BackfillRequest.payload()``. Odd/manual payloads stay with Python, preserving ADR-0094's
#: "Rust steps aside" rule. The provider list is ``PAYLOAD_RULES`` in
#: ``crates/agici-jobs/src/model.rs``; the two change in the same commit, never separately
#: (ADR-0091, rule 4), and a test holds them equal. A constant, not a setting: a flag per process
#: could leave a job with no owner.
RUST_OWNED_JOBS: tuple[tuple[str, str, str], ...] = (
    ("market_data.backfill", "provider_id", "coinbase_exchange"),
)


_JSON_INTEGER = r"^-?(0|[1-9][0-9]*)$"
_CANONICAL_UUID = (
    r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
    r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$"
)
_I64_MIN = -(2**63)
_I64_MAX = 2**63 - 1


def _canonical_json_integer(key: str) -> ColumnElement[Any]:
    """A safe NUMERIC expression for a JSON integer, else SQL NULL.

    The cast is guarded by ``CASE`` so a hostile string/object cannot turn a worker claim into a
    database error. PostgreSQL NUMERIC is used for the bounds check before Rust reads the value as
    i64.
    """

    value = Job.payload[key]
    rendered = value.astext
    return case(
        (
            and_(
                func.jsonb_typeof(value) == "number",
                rendered.op("~")(_JSON_INTEGER),
            ),
            cast(rendered, Numeric),
        ),
        else_=None,
    )


def _rust_owned() -> ColumnElement[bool]:
    """True only for a canonical job payload the Rust handler can execute.

    This predicate is mirrored by ``RUST_CLAIM_FILTER_SQL`` in ``agici-jobs`` and covered on both
    claim and expired-lease recovery paths. Payloads outside the verified grammar remain visible
    to Python instead of being claimed and failed by Rust.
    """

    timeframe = _canonical_json_integer("timeframe_seconds")
    start = _canonical_json_integer("start_ns")
    end = _canonical_json_integer("end_ns")
    backfill = and_(
        Job.job_type == "market_data.backfill",
        func.jsonb_typeof(Job.payload) == "object",
        func.jsonb_typeof(Job.payload["instrument_id"]) == "string",
        Job.payload["instrument_id"].astext.op("~")(_CANONICAL_UUID),
        func.jsonb_typeof(Job.payload["provider_id"]) == "string",
        Job.payload["provider_id"].astext == "coinbase_exchange",
        func.jsonb_typeof(Job.payload["feed_id"]) == "string",
        func.jsonb_typeof(Job.payload["data_kind"]) == "string",
        Job.payload["data_kind"].astext == "BAR",
        func.jsonb_typeof(Job.payload["adjustment_mode"]) == "string",
        Job.payload["adjustment_mode"].astext.in_(
            (
                "RAW",
                "SPLIT_ADJUSTED",
                "DIVIDEND_ADJUSTED",
                "SPINOFF_ADJUSTED",
                "ALL_PROVIDER_ADJUSTED",
                "DERIVED_CUSTOM",
            )
        ),
        func.jsonb_typeof(Job.payload["session_policy"]) == "string",
        Job.payload["session_policy"].astext.in_(
            ("REGULAR_ONLY", "EXTENDED", "ALL_PROVIDER", "CONTINUOUS", "REFERENCE_DAILY")
        ),
        timeframe.between(1, _I64_MAX),
        start.between(_I64_MIN, _I64_MAX),
        end.between(_I64_MIN, _I64_MAX),
        start < end,
    )
    # Missing JSON keys yield SQL NULL; ownership is fail-closed to Python, never UNKNOWN.
    return func.coalesce(backfill, False)


class JobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # -- producer side ---------------------------------------------------

    async def insert_idempotent(
        self,
        *,
        job_type: str,
        payload: dict[str, Any],
        priority: int,
        max_attempts: int,
        available_at: datetime,
        idempotency_key: str | None,
    ) -> tuple[Job, bool]:
        """``(job, created)``. With an ``idempotency_key`` the insert is
        ``ON CONFLICT DO NOTHING`` against the partial unique index, so
        two submissions of the same ``(job_type, key)`` yield one
        logical job (M1.44 case 5) — race-free, unlike select-then-insert."""

        values = {
            "id": uuid.uuid4(),
            "job_type": job_type,
            "status": JobStatus.QUEUED.value,
            "priority": priority,
            "payload": payload,
            "attempt_count": 0,
            "max_attempts": max_attempts,
            "available_at": available_at,
            "idempotency_key": idempotency_key,
        }
        statement = pg_insert(Job).values(**values)
        if idempotency_key is not None:
            statement = statement.on_conflict_do_nothing(
                index_elements=["job_type", "idempotency_key"],
                index_where=text("idempotency_key IS NOT NULL"),
            )
        inserted_id = (
            await self._session.execute(statement.returning(Job.id))
        ).scalar_one_or_none()
        if inserted_id is not None:
            created = (
                await self._session.execute(
                    select(Job)
                    .where(Job.id == inserted_id)
                    .execution_options(populate_existing=True)
                )
            ).scalar_one()
            return created, True

        existing = (
            await self._session.execute(
                select(Job).where(Job.job_type == job_type, Job.idempotency_key == idempotency_key)
            )
        ).scalar_one()
        return existing, False

    async def get(self, job_id: uuid.UUID) -> Job | None:
        # populate_existing: a row already in this session's identity map
        # (e.g. touched by an earlier bulk UPDATE) must show current values.
        return (
            await self._session.execute(
                select(Job).where(Job.id == job_id).execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()

    async def cancel_if_queued(self, job_id: uuid.UUID, now: datetime) -> bool:
        result = await self._session.execute(
            update(Job)
            .where(Job.id == job_id, Job.status == JobStatus.QUEUED.value)
            .values(status=JobStatus.CANCELLED.value, finished_at=now)
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    # -- worker side -----------------------------------------------------

    async def claim_next(
        self, *, worker_id: str, now: datetime, lease_seconds: float
    ) -> Job | None:
        """M1.15.2: ``SELECT ... FOR UPDATE SKIP LOCKED`` the best queued,
        available job, then mark it running with a lease and a bumped
        attempt count — all in the caller's (soon committed) transaction,
        so two workers can never both hold the same job."""

        job = (
            await self._session.execute(
                select(Job)
                .where(
                    Job.status == JobStatus.QUEUED.value,
                    Job.available_at <= now,
                    not_(_rust_owned()),  # a Coinbase backfill belongs to the Rust worker
                )
                .order_by(Job.priority.asc(), Job.created_at.asc())
                .with_for_update(skip_locked=True)
                .limit(1)
            )
        ).scalar_one_or_none()
        if job is None:
            return None
        job.status = JobStatus.RUNNING.value
        job.lease_owner = worker_id
        job.lease_expires_at = now + timedelta(seconds=lease_seconds)
        job.attempt_count += 1
        job.started_at = now
        await self._session.flush()
        return job

    async def renew_lease(
        self, job_id: uuid.UUID, *, worker_id: str, lease_expires_at: datetime
    ) -> bool:
        result = await self._session.execute(
            update(Job)
            .where(
                Job.id == job_id,
                Job.status == JobStatus.RUNNING.value,
                Job.lease_owner == worker_id,
            )
            .values(lease_expires_at=lease_expires_at)
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def complete(
        self, job_id: uuid.UUID, *, worker_id: str, result: dict[str, Any], now: datetime
    ) -> bool:
        outcome = await self._session.execute(
            update(Job)
            .where(
                Job.id == job_id,
                Job.status == JobStatus.RUNNING.value,
                Job.lease_owner == worker_id,
            )
            .values(
                status=JobStatus.SUCCEEDED.value,
                result=result,
                error_code=None,
                error_message=None,
                finished_at=now,
                lease_owner=None,
                lease_expires_at=None,
            )
        )
        return bool(outcome.rowcount)  # type: ignore[attr-defined]

    async def fail_or_retry(
        self,
        job_id: uuid.UUID,
        *,
        worker_id: str,
        error_code: str,
        error_message: str,
        now: datetime,
        retry_at: datetime | None,
    ) -> bool:
        """Terminal failure, or — when ``retry_at`` is given — back to
        ``queued`` for a later attempt. The caller decides retry
        eligibility (retry-safe handler and attempts remaining)."""

        values: dict[str, Any] = {
            "error_code": error_code,
            "error_message": error_message,
            "lease_owner": None,
            "lease_expires_at": None,
        }
        if retry_at is None:
            values.update(status=JobStatus.FAILED.value, finished_at=now)
        else:
            values.update(status=JobStatus.QUEUED.value, available_at=retry_at)
        outcome = await self._session.execute(
            update(Job)
            .where(
                Job.id == job_id,
                Job.status == JobStatus.RUNNING.value,
                Job.lease_owner == worker_id,
            )
            .values(**values)
        )
        return bool(outcome.rowcount)  # type: ignore[attr-defined]

    async def recover_expired_leases(
        self, *, now: datetime, retry_safe_job_types: Collection[str]
    ) -> tuple[int, int]:
        """M1.15.3 recovery scan. For each ``running`` job whose lease
        expired: a retry-safe job with attempts left goes back to
        ``queued`` (once per expiry — its lease is cleared, so a second
        scan can't requeue it again); everything else **fails closed**
        (``failed`` + a distinct error code) for manual inspection rather
        than re-running something with possible external side effects.
        Returns ``(requeued, failed_closed)``."""

        expired = (
            (
                await self._session.execute(
                    select(Job)
                    .where(
                        Job.status == JobStatus.RUNNING.value,
                        Job.lease_expires_at < now,
                        not_(_rust_owned()),  # the Rust worker recovers its own
                    )
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        requeued = failed = 0
        for job in expired:
            job.lease_owner = None
            job.lease_expires_at = None
            if job.job_type in retry_safe_job_types and job.attempt_count < job.max_attempts:
                job.status = JobStatus.QUEUED.value
                job.available_at = now
                requeued += 1
            else:
                job.status = JobStatus.FAILED.value
                job.finished_at = now
                job.error_code = (
                    LEASE_EXPIRED_CODE
                    if job.job_type in retry_safe_job_types
                    else LEASE_EXPIRED_UNSAFE_CODE
                )
                job.error_message = "worker lease expired before the job finished"
                failed += 1
        await self._session.flush()
        return requeued, failed
