"""The setup check (owner only, read-only). It reports presence, never a value."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_db
from trading_platform.auth.dependencies import require_owner
from trading_platform.core.config import Settings, get_settings
from trading_platform.db.models.user import User
from trading_platform.meta.setup_check import setup_items

router = APIRouter(prefix="/setup", tags=["setup"])


class SetupItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    unlocks: str
    cost: str
    state: Literal["READY", "NEEDS_ACTION", "NOT_BUILT"]
    env_vars: list[str]
    steps: list[str]
    url: str | None
    note: str | None


class SetupOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[SetupItemOut]
    needs_action: int


@router.get("", response_model=SetupOut)
async def get_setup(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SetupOut:
    items = [
        SetupItemOut(
            id=item.connection.id,
            title=item.connection.title,
            unlocks=item.connection.unlocks,
            cost=item.connection.cost,
            state=item.state.value,
            env_vars=list(item.connection.env_vars),
            steps=list(item.connection.steps),
            url=item.connection.url,
            note=item.connection.note,
        )
        for item in await setup_items(
            session,
            desktop=settings.desktop_mode,
            coinbase=settings.market_data_coinbase_enabled,
        )
    ]
    return SetupOut(items=items, needs_action=sum(i.state == "NEEDS_ACTION" for i in items))
