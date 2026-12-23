"""``GET /api/v1/agent/status``: what the agent may use on this computer, and what it is using.

Owner only, read only. The limits come from the computer check (``local_ai``): chats the assistant
may run at once, agent browsers, and live AI traders. Browsers are reported honestly: until an
engine is connected, none can be opened.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_db
from trading_platform.api.routes.ai import get_run_manager
from trading_platform.api.routes.local_ai import get_hardware
from trading_platform.assistant.limits import RunLimiter
from trading_platform.assistant.run_manager import RunManager
from trading_platform.auth.dependencies import require_owner
from trading_platform.browsers import BrowserPool, NoBrowserEngine
from trading_platform.db.models.user import User
from trading_platform.local_ai.hardware import Hardware
from trading_platform.local_ai.recommend import capacity
from trading_platform.traders.models import AiTraderRow

router = APIRouter(prefix="/agent", tags=["agent"])


class UsageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int
    in_use: int


class BrowsersOut(UsageOut):
    engine: str | None  # the connected engine's name; None until one is connected
    connected: bool


class AgentStatusOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    basis: str  # what the limits were worked out from
    chats: UsageOut
    browsers: BrowsersOut
    traders: UsageOut


def apply_chat_limit(limiter: RunLimiter, machine: Hardware) -> int:
    """Let this computer's check set how many assistant chats may run at once (at least one)."""

    limiter.max_concurrent = capacity(machine).chats
    return limiter.max_concurrent


def get_browser_pool(request: Request) -> BrowserPool:
    """One pool for the whole app; the limit follows this computer's check."""

    pool: BrowserPool | None = getattr(request.app.state, "browser_pool", None)
    if pool is None:
        pool = BrowserPool(NoBrowserEngine(), lambda: capacity(get_hardware()).browsers)
        request.app.state.browser_pool = pool
    return pool


@router.get("/status", response_model=AgentStatusOut)
async def agent_status(
    owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    machine: Annotated[Hardware, Depends(get_hardware)],
    manager: Annotated[RunManager, Depends(get_run_manager)],
    pool: Annotated[BrowserPool, Depends(get_browser_pool)],
) -> AgentStatusOut:
    limits = capacity(machine)
    live = await session.scalar(
        select(func.count())
        .select_from(AiTraderRow)
        .where(AiTraderRow.user_id == owner.id, AiTraderRow.status != "RETIRED")
    )
    connected = await pool.port.available()
    return AgentStatusOut(
        basis=limits.basis,
        chats=UsageOut(limit=limits.chats, in_use=manager.active),
        browsers=BrowsersOut(
            limit=limits.browsers,
            in_use=pool.open_count,
            engine=pool.port.name if connected else None,
            connected=connected,
        ),
        traders=UsageOut(limit=limits.traders, in_use=int(live or 0)),
    )
