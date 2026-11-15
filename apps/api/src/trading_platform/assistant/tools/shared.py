"""What the market-reading tools share: the instrument check and the chart's session policy."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.assistant.tools.registry import ToolAuthorizer, ToolContext
from trading_platform.instruments.models import Instrument
from trading_platform.marketdata.enums import SessionPolicy


def instrument_exists(sessions: async_sessionmaker[AsyncSession]) -> ToolAuthorizer:
    """Authorizes a call that names an ``instrument_id``: the instrument must exist."""

    async def authorize(arguments: Mapping[str, Any], context: ToolContext) -> bool:
        async with sessions() as session:
            return await session.get(Instrument, uuid.UUID(arguments["instrument_id"])) is not None

    return authorize


def session_policy_of(context: ToolContext) -> SessionPolicy:
    """The session policy comes from the open chart, never the model; regular hours otherwise."""

    chart = context.workspace.chart if context.workspace else None
    return SessionPolicy(chart.session_mode) if chart is not None else SessionPolicy.REGULAR_ONLY
