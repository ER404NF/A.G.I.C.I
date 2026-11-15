"""``/api/v1/market-data/backfills`` (M4.77, M4.82-M4.84).

* ``POST`` (owner + CSRF): plan what is missing for a range and, when there is something the
  configured provider can still serve, enqueue ONE idempotent ``market_data.backfill`` job.
  Nothing is enqueued for a range that is already covered, that the provider withholds (newest
  window) or that has no adapter in this build - the answer says why instead.
* ``GET /{job_id}`` (owner): the job status and result, only for backfill jobs.

The browser never names a provider URL; ``provider_preference`` must pass the source policy.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import ClientInfo, get_client_info, get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.routes.market_data import SourceOut, _to_ns, get_market_data_service
from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.auth.service import AuthenticatedSession
from trading_platform.core.clock import Clock
from trading_platform.db.models.user import User
from trading_platform.jobs.queue import JobQueue, PostgresJobQueue
from trading_platform.jobs.schemas import JobOut
from trading_platform.marketdata.backfill import BACKFILL_JOB_TYPE
from trading_platform.marketdata.enums import SessionPolicy
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.providers import registry
from trading_platform.marketdata.query_service import (
    InstrumentNotFoundError,
    MarketDataQueryService,
)

router = APIRouter(prefix="/market-data/backfills", tags=["market-data"])

USER_BACKFILL_PRIORITY = 50  # ahead of the default 100 (spec P1)
MAX_RANGE_DAYS = 3_660

BackfillState = Literal["QUEUED", "EXISTING", "ALREADY_COVERED", "NOTHING_FETCHABLE", "UNAVAILABLE"]


class BackfillCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: uuid.UUID
    timeframe_seconds: int
    start: datetime
    end: datetime
    session_policy: SessionPolicy = SessionPolicy.ALL_PROVIDER
    provider_preference: str | None = None


class IntervalOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_ns: str
    end_ns: str


class BackfillOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: BackfillState
    job_id: uuid.UUID | None
    source: SourceOut | None
    missing: list[IntervalOut]
    notes: list[str]
    reason: str | None


def _queue(
    session: Annotated[AsyncSession, Depends(get_db)], clock: Annotated[Clock, Depends(get_clock)]
) -> JobQueue:
    return PostgresJobQueue(session, clock)


@router.post("", response_model=BackfillOut, status_code=status.HTTP_202_ACCEPTED)
async def create_backfill(
    body: BackfillCreate,
    response: Response,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    _owner: Annotated[User, Depends(require_owner)],
    service: Annotated[MarketDataQueryService, Depends(get_market_data_service)],
    queue: Annotated[JobQueue, Depends(_queue)],
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
    client: Annotated[ClientInfo, Depends(get_client_info)],
) -> BackfillOut:
    start_ns, end_ns = _to_ns(body.start), _to_ns(body.end)
    if not start_ns < end_ns:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`start` must be before `end`.")
    if body.timeframe_seconds < 1 or body.timeframe_seconds > 7 * 86_400:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`timeframe_seconds` is out of range.")
    if end_ns - start_ns > MAX_RANGE_DAYS * 86_400 * NS_PER_SECOND:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "The range is too large for one backfill.")
    try:
        plan = await service.plan_backfill(
            body.instrument_id,
            timeframe_seconds=body.timeframe_seconds,
            start_ns=start_ns,
            end_ns=end_ns,
            now_ns=int(clock.now().timestamp()) * NS_PER_SECOND,
            session_policy=body.session_policy,
            provider_preference=body.provider_preference,
        )
    except InstrumentNotFoundError as exc:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Instrument not found.") from exc

    source = (
        SourceOut(
            provider_id=plan.source.provider_id,
            feed_id=plan.source.feed_id,
            quality=plan.source.quality.value,
        )
        if plan.source
        else None
    )
    missing = [IntervalOut(start_ns=str(s), end_ns=str(e)) for s, e in plan.missing]

    def answer(
        state: BackfillState, job_id: uuid.UUID | None = None, reason: str | None = None
    ) -> BackfillOut:
        return BackfillOut(
            status=state,
            job_id=job_id,
            source=source,
            missing=missing,
            notes=plan.notes,
            reason=reason,
        )

    if plan.request is None:
        response.status_code = status.HTTP_200_OK
        return answer("UNAVAILABLE", reason=plan.unavailable_reason)
    adapter_reason = registry.unavailable_reason(plan.request.provider_id)
    if adapter_reason is not None:
        response.status_code = status.HTTP_200_OK
        return answer("UNAVAILABLE", reason=adapter_reason)
    if not plan.missing:
        response.status_code = status.HTTP_200_OK
        return answer("NOTHING_FETCHABLE" if plan.notes else "ALREADY_COVERED")

    # the key covers every semantic field AND the work still to do, so a repeat while the job is
    # pending is the same job, and a later request after new data became fetchable is not blocked
    work = hashlib.sha256(repr(plan.missing).encode()).hexdigest()[:12]
    key = f"{plan.request.idempotency_key()}:{work}"
    job, created = await queue.enqueue(
        BACKFILL_JOB_TYPE,
        plan.request.payload(),
        priority=USER_BACKFILL_PRIORITY,
        idempotency_key=key,
    )
    if not created and job.status in ("failed", "cancelled"):
        # a job that finished unsuccessfully must not block a deliberate retry
        job, created = await queue.enqueue(
            BACKFILL_JOB_TYPE,
            plan.request.payload(),
            priority=USER_BACKFILL_PRIORITY,
            idempotency_key=f"{key}:retry-{str(job.id)[:8]}",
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
        response.status_code = status.HTTP_200_OK
    await session.commit()
    return answer("QUEUED" if created else "EXISTING", job_id=job.id)


@router.get("/{job_id}", response_model=JobOut)
async def get_backfill(
    job_id: uuid.UUID,
    _owner: Annotated[User, Depends(require_owner)],
    queue: Annotated[JobQueue, Depends(_queue)],
) -> JobOut:
    job = await queue.get(job_id)
    if job is None or job.job_type != BACKFILL_JOB_TYPE:
        raise ApiError(ErrorCode.JOB_NOT_FOUND, "Backfill job not found.")
    return JobOut.model_validate(job)
