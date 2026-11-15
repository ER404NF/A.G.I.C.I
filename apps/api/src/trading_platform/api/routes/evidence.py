"""Evidence for an AI, read only (M9.29, M9.31, M9.42 step 41). Owner-only.

``GET /api/v1/events/{event_id}/evidence`` and ``GET /api/v1/instruments/{instrument_id}/evidence``
return the structured evidence document of ``news/evidence.py``: the events and the items behind
them, who published them, when they said so and when this system first knew, the companies and
instruments they concern, whether they were corrected, and an id for each piece to cite.

Every string that came from outside this system is under ``untrusted`` and is data, not
instructions (M9.31). The document is as of a decision time (``as_of``, now when empty) and nothing
available after that moment is in it (M9.14): evidence requested for the past is the past.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_clock, get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.auth.dependencies import require_owner
from trading_platform.core.clock import Clock
from trading_platform.db.models.user import User
from trading_platform.news.evidence import (
    MAX_EVENTS,
    EvidencePackage,
    build_evidence,
    events_for_instrument,
)
from trading_platform.news.models import MarketEvent

router = APIRouter(tags=["evidence"])

DEFAULT_EVENTS = 20


def _decision_time(as_of: datetime | None, clock: Clock) -> datetime:
    if as_of is not None and as_of.tzinfo is None:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`as_of` must include a time zone.")
    return as_of if as_of is not None else clock.now()


@router.get("/events/{event_id}/evidence", response_model=EvidencePackage)
async def get_event_evidence(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
    event_id: uuid.UUID,
    as_of: datetime | None = None,
) -> EvidencePackage:
    """The evidence for one event as the system knew it at ``as_of``."""

    decision = _decision_time(as_of, clock)
    event = await session.get(MarketEvent, event_id)
    if event is None or event.first_public_observed_at > decision:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Event not found.")
    return await build_evidence(session, [event], decision)


@router.get("/instruments/{instrument_id}/evidence", response_model=EvidencePackage)
async def get_instrument_evidence(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    clock: Annotated[Clock, Depends(get_clock)],
    instrument_id: uuid.UUID,
    as_of: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_EVENTS)] = DEFAULT_EVENTS,
) -> EvidencePackage:
    """The newest ``limit`` events about an instrument (linked to it, or to an issuer that issued it
    that day) known by ``as_of``, with their evidence, oldest first."""

    decision = _decision_time(as_of, clock)
    events = await events_for_instrument(session, instrument_id, decision, limit)
    if events is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Instrument not found.")
    return await build_evidence(session, events, decision)
