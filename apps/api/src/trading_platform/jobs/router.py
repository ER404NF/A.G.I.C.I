"""``/api/v1/jobs`` routes (M1.5.4, M1.15.4).

* ``POST /api/v1/jobs/self-test`` — owner + CSRF; enqueues a
  ``system.self_test`` job (optional ``Idempotency-Key`` header makes a
  repeat submission return the same logical job) and writes the
  ``job.created`` audit row in the same transaction (M1.23).
* ``GET /api/v1/jobs/{job_id}`` — owner; ``JOB_NOT_FOUND`` (404) if absent.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import ClientInfo, get_client_info, get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.auth.service import AuthenticatedSession
from trading_platform.core.clock import Clock
from trading_platform.db.models.user import User
from trading_platform.jobs.handlers import SELF_TEST_JOB_TYPE
from trading_platform.jobs.queue import JobQueue, PostgresJobQueue
from trading_platform.jobs.schemas import JobOut, SelfTestRequest

router = APIRouter(prefix="/jobs", tags=["jobs"])

_MAX_IDEMPOTENCY_KEY_CHARS = 200


def get_job_queue(
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> JobQueue:
    return PostgresJobQueue(session, clock)


@router.post("/self-test", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
async def enqueue_self_test(
    body: SelfTestRequest,
    response: Response,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    _owner: Annotated[User, Depends(require_owner)],
    queue: Annotated[JobQueue, Depends(get_job_queue)],
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
    client: Annotated[ClientInfo, Depends(get_client_info)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JobOut:
    if idempotency_key is not None and not (0 < len(idempotency_key) <= _MAX_IDEMPOTENCY_KEY_CHARS):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Idempotency-Key must be 1-200 characters.")

    job, created = await queue.enqueue(
        SELF_TEST_JOB_TYPE, {"message": body.message}, idempotency_key=idempotency_key
    )
    if created:
        AuditRepository(session).add(
            build_audit_event(
                AuditEventName.JOB_CREATED,
                occurred_at=clock.now(),
                outcome="success",
                severity="info",
                actor_type="user",
                actor_user_id=auth.user.id,
                request_id=client.request_id,
                resource_type="job",
                resource_id=str(job.id),
                metadata={"job_type": job.job_type},
            )
        )
    else:
        response.status_code = status.HTTP_200_OK  # existing logical job
    await session.commit()
    return JobOut.model_validate(job)


@router.get("/{job_id}", response_model=JobOut)
async def get_job(
    job_id: uuid.UUID,
    _owner: Annotated[User, Depends(require_owner)],
    queue: Annotated[JobQueue, Depends(get_job_queue)],
) -> JobOut:
    job = await queue.get(job_id)
    if job is None:
        raise ApiError(ErrorCode.JOB_NOT_FOUND, "Job not found.")
    return JobOut.model_validate(job)
