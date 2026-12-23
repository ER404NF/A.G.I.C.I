"""``POST /system/restart`` (ADR-0103): owner + CSRF, installed app only.

The request carries nothing but the wish to restart. The API process ends itself with a fixed exit
status and the launcher starts the same fixed command again; no command, path or argument can be
passed along.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import ClientInfo, get_client_info, get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.auth.dependencies import require_csrf, require_owner
from trading_platform.auth.service import AuthenticatedSession
from trading_platform.core.clock import Clock
from trading_platform.core.config import Settings, get_settings
from trading_platform.db.models.user import User

router = APIRouter(prefix="/system", tags=["system"])


class RestartOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    restarting: Literal[True] = True


@router.post("/restart", response_model=RestartOut, status_code=status.HTTP_202_ACCEPTED)
async def restart(
    request: Request,
    auth: Annotated[AuthenticatedSession, Depends(require_csrf)],
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
    client: Annotated[ClientInfo, Depends(get_client_info)],
) -> RestartOut:
    request_restart: Callable[[], None] | None = request.app.state.request_restart
    if not settings.desktop_mode or request_restart is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Not found.")
    AuditRepository(session).add(
        build_audit_event(
            AuditEventName.APP_RESTART_REQUESTED,
            occurred_at=clock.now(),
            outcome="success",
            severity="info",
            actor_type="user",
            actor_user_id=auth.user.id,
            request_id=client.request_id,
        )
    )
    await session.commit()
    request_restart()
    return RestartOut()
