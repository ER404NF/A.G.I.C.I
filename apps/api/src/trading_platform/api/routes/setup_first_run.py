"""First run of the installed app (ADR-0103): create the owner once, load the instrument list.

``POST /setup/owner`` is public because nobody can be signed in yet. What protects it: it exists
only in desktop mode, only while there is no owner, and only for a caller holding the one-time
token the launcher made and passed to the app's own window. Wrong tokens are counted and refused.

``POST /setup/reset-password`` is public for the same reason and protected the same way. Its token
exists only after the user started the launcher with ``--reset-password`` on this computer: the
launcher leaves the token's hash and an end time in a private file, and one reset uses it up.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import ClientInfo, get_client_info, get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.auth.dependencies import (
    get_login_limiter,
    origin_is_allowed,
    require_csrf,
    require_owner,
)
from trading_platform.auth.owner import MIN_PASSWORD_LENGTH, create_owner
from trading_platform.auth.service import (
    AuthenticatedSession,
    coarse_client_key,
    login_rate_keys,
    normalize_email,
)
from trading_platform.core.clock import Clock
from trading_platform.core.config import Settings, get_settings
from trading_platform.core.rate_limit import InProcessRateLimiter, RateLimitRule
from trading_platform.db.models.job import Job
from trading_platform.db.models.user import User
from trading_platform.jobs.queue import JobQueue
from trading_platform.jobs.router import get_job_queue
from trading_platform.jobs.schemas import JobOut, JobStatus
from trading_platform.meta.instrument_refresh import JOB_TYPE as REFRESH_JOB_TYPE

router = APIRouter(prefix="/setup", tags=["setup"])

_WRONG_TOKEN_RULE = RateLimitRule(max_attempts=5, window=timedelta(minutes=5))
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+")
_REFRESH_LOCK_KEY = 0x494E535452


class FirstRunOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    desktop: bool
    owner_required: bool


class OwnerCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: SecretStr = Field(min_length=1, max_length=200)
    email: str = Field(min_length=3, max_length=320)
    password: SecretStr = Field(min_length=MIN_PASSWORD_LENGTH, max_length=1024)


class OwnerCreatedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str


class PasswordResetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: SecretStr = Field(min_length=1, max_length=200)
    password: SecretStr = Field(min_length=MIN_PASSWORD_LENGTH, max_length=1024)


def _require_desktop_page(settings: Settings, client: ClientInfo) -> None:
    if not settings.desktop_mode:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Not found.")
    if not origin_is_allowed(settings, client):
        raise ApiError(ErrorCode.AUTH_FORBIDDEN, "Forbidden.")


async def _refuse_when_blocked(limiter: InProcessRateLimiter, key: str) -> None:
    gate = await limiter.peek(key, _WRONG_TOKEN_RULE)
    if not gate.allowed:
        wait = gate.retry_after or _WRONG_TOKEN_RULE.window
        raise ApiError(
            ErrorCode.RATE_LIMITED,
            "Too many attempts. Wait a few minutes.",
            details={"retry_after_seconds": int(wait.total_seconds()) + 1},
        )


def _token_matches(token: SecretStr, expected_sha256: str | None) -> bool:
    given = hashlib.sha256(token.get_secret_value().encode()).hexdigest()
    return expected_sha256 is not None and secrets.compare_digest(given, expected_sha256)


async def _record_refusal(
    session: AsyncSession, event: AuditEventName, clock: Clock, client: ClientInfo
) -> None:
    AuditRepository(session).add(
        build_audit_event(
            event,
            occurred_at=clock.now(),
            outcome="failure",
            severity="warning",
            actor_type="anonymous",
            request_id=client.request_id,
            metadata={"reason": "wrong_token"},
        )
    )
    await session.commit()


def _pending_reset(path: Path | None, now: float) -> str | None:
    """The hash of the reset token that is valid now. Anything unreadable counts as none."""

    if path is None:
        return None
    try:
        request = json.loads(path.read_text(encoding="utf-8"))
        digest, expires_at = request["token_sha256"], request["expires_at"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(digest, str) or not digest.isascii() or not isinstance(expires_at, int):
        return None
    return digest if now < expires_at else None


def _use_up(path: Path) -> bool:
    """Deleting the file is what makes the token single use: only one request can do it."""

    try:
        path.unlink()
    except OSError:
        return False
    return True


async def _owner_exists(session: AsyncSession) -> bool:
    found = await session.execute(select(User.id).where(User.is_owner.is_(True)).limit(1))
    return found.first() is not None


@router.get("/first-run", response_model=FirstRunOut)
async def get_first_run(
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FirstRunOut:
    response.headers["Cache-Control"] = "no-store"
    return FirstRunOut(
        desktop=settings.desktop_mode, owner_required=not await _owner_exists(session)
    )


@router.post("/owner", response_model=OwnerCreatedOut, status_code=status.HTTP_201_CREATED)
async def create_first_owner(
    body: OwnerCreateIn,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
    limiter: Annotated[InProcessRateLimiter, Depends(get_login_limiter)],
    client: Annotated[ClientInfo, Depends(get_client_info)],
) -> OwnerCreatedOut:
    _require_desktop_page(settings, client)
    if await _owner_exists(session):
        raise ApiError(ErrorCode.CONFLICT, "The owner account already exists. Sign in instead.")

    key = f"setup-owner:{coarse_client_key(client.ip)}"
    await _refuse_when_blocked(limiter, key)
    if not _token_matches(body.token, settings.desktop_owner_token_sha256):
        await limiter.check(key, _WRONG_TOKEN_RULE)
        await _record_refusal(session, AuditEventName.OWNER_CREATE_REJECTED, clock, client)
        raise ApiError(
            ErrorCode.AUTH_FORBIDDEN,
            "This setup link is not valid. Close the app and open it again.",
        )

    email = normalize_email(body.email)
    if _EMAIL.fullmatch(email) is None:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Enter an email address.")
    created, _detail = await create_owner(
        request.app.state.session_factory,
        email=email,
        password=body.password.get_secret_value(),
        recover=False,
        clock=clock,
        actor_type="anonymous",
    )
    if not created:  # another request was first
        raise ApiError(ErrorCode.CONFLICT, "The owner account already exists. Sign in instead.")
    return OwnerCreatedOut(email=email)


@router.post("/reset-password", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(
    body: PasswordResetIn,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
    limiter: Annotated[InProcessRateLimiter, Depends(get_login_limiter)],
    client: Annotated[ClientInfo, Depends(get_client_info)],
) -> None:
    """A new password for the owner; every session ends and nobody is signed in by this."""

    _require_desktop_page(settings, client)
    key = f"setup-reset:{coarse_client_key(client.ip)}"
    await _refuse_when_blocked(limiter, key)
    refused = ApiError(
        ErrorCode.AUTH_FORBIDDEN,
        "This link is no longer valid. Start the password reset from the Start menu again.",
    )
    path = settings.desktop_reset_file
    expected = await asyncio.to_thread(_pending_reset, path, clock.now().timestamp())
    if path is None or not _token_matches(body.token, expected):
        await limiter.check(key, _WRONG_TOKEN_RULE)
        await _record_refusal(session, AuditEventName.OWNER_RECOVERY_REJECTED, clock, client)
        raise refused
    email = await session.scalar(
        select(User.email).where(User.is_owner.is_(True)).order_by(User.created_at).limit(1)
    )
    if email is None:
        raise ApiError(ErrorCode.CONFLICT, "There is no account yet. Create one first.")
    if not await asyncio.to_thread(_use_up, path):  # another request was first
        raise refused
    await create_owner(
        request.app.state.session_factory,
        email=email,
        password=body.password.get_secret_value(),
        recover=True,
        clock=clock,
        actor_type="anonymous",
    )
    # whoever forgot a password has often just used up the sign-in attempts too
    for counter in login_rate_keys(email, client.ip):
        await limiter.reset(counter)


@router.post("/instruments/refresh", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
async def refresh_instruments(
    response: Response,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    _owner: Annotated[User, Depends(require_owner)],
    queue: Annotated[JobQueue, Depends(get_job_queue)],
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
    client: Annotated[ClientInfo, Depends(get_client_info)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> JobOut:
    """202 with the new job, or 200 with the one that is already waiting or running. 404 in the
    installed app, which has a built-in list and downloads none."""

    if settings.desktop_mode:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Not found.")
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _REFRESH_LOCK_KEY})
    active = await session.scalar(
        select(Job)
        .where(
            Job.job_type == REFRESH_JOB_TYPE,
            Job.status.in_((JobStatus.QUEUED.value, JobStatus.RUNNING.value)),
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    if active is not None:
        response.status_code = status.HTTP_200_OK
        return JobOut.model_validate(active)
    job, _created = await queue.enqueue(REFRESH_JOB_TYPE, {})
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
    result = JobOut.model_validate(job)
    await session.commit()
    return result
