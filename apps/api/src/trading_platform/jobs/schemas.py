"""Job state-transition rules (M1.15, M1.26.1).

Source: spec/milestones/M01.md, M1.15.2 (Claim algorithm), M1.15.3
(Lease handling), M1.26.1 ("Must include: job state transitions" as a
required *unit* test — no network/database, unlike M1.15.2's own
claim algorithm which genuinely needs PostgreSQL's `SKIP LOCKED`).

This module is deliberately narrow: it is the pure state-machine rules
only (which status transitions are ever legal, and when a
lease-expired job may be requeued), with no database/queue/worker code
— those need real PostgreSQL and are still correctly unbuilt (M1.15.1
Queue interface, M1.15.5 Worker entrypoint). `JobStatus`'s values must
stay in sync with `db.models.job.JOB_STATUSES` (the table's own CHECK
constraint) — enforced by a test, not just convention.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class InvalidJobStateTransition(ValueError):
    def __init__(self, current: JobStatus, target: JobStatus) -> None:
        super().__init__(f"cannot transition job from {current!r} to {target!r}")
        self.current = current
        self.target = target


_ALLOWED_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.QUEUED: frozenset({JobStatus.RUNNING, JobStatus.CANCELLED}),
    # M1.15.3: an expired, retry-safe lease may return a running job to
    # queued (see `can_requeue_after_lease_expiry` below for the gate).
    JobStatus.RUNNING: frozenset({JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.QUEUED}),
    JobStatus.SUCCEEDED: frozenset(),
    JobStatus.FAILED: frozenset(),
    JobStatus.CANCELLED: frozenset(),
}


def can_transition(current: JobStatus, target: JobStatus) -> bool:
    return target in _ALLOWED_TRANSITIONS[current]


def require_transition(current: JobStatus, target: JobStatus) -> None:
    """Raises `InvalidJobStateTransition` instead of silently allowing
    an impossible state change (e.g. resurrecting a `succeeded` job)."""

    if not can_transition(current, target):
        raise InvalidJobStateTransition(current, target)


def can_requeue_after_lease_expiry(
    *, attempt_count: int, max_attempts: int, retry_safe: bool
) -> bool:
    """M1.15.3: 'Recovery scan may requeue a running job when:
    lease_expires_at < now() and job type is retry-safe and
    attempt_count < max_attempts. If retry safety is unknown, fail
    closed and require manual inspection rather than duplicating
    external side effects.'

    Callers are responsible for the `lease_expires_at < now()` half
    (a real-time check, not a pure-logic one) — this function is only
    the retry-safety/attempt-count gate."""

    return retry_safe and attempt_count < max_attempts


class SelfTestRequest(BaseModel):
    """``POST /api/v1/jobs/self-test`` body (M1.15.4)."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(default="hello-worker", min_length=1, max_length=200)


class JobOut(BaseModel):
    """Public view of a job. The ``payload`` is deliberately not exposed:
    later job types may carry sensitive inputs, and nothing in M1 needs
    a client to read one back."""

    model_config = ConfigDict(extra="forbid", from_attributes=True)

    id: uuid.UUID
    job_type: str
    status: JobStatus
    priority: int
    attempt_count: int
    max_attempts: int
    result: dict[str, Any] | None
    error_code: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
