"""How price responded to an event, read only (M9.24). Owner-only.

``GET /api/v1/events/{event_id}/price-outcomes?instrument_id=...`` derives, from stored market data,
the returns after 1 minute, 5 minutes, 15 minutes, 1 hour and 1 day, the maximum favorable and
adverse excursion, and the volume and volatility response, anchored at the moment this system first
knew of the event (M9.14). The definitions are in ``news/event_outcomes.py`` and ADR-0044 and are
repeated in the response.

These are DERIVED outcomes, kept apart from the evidence an AI is given (M9.24): they are computed
from the bars after the event, so they are research about the past, never an input to a decision
made at the event's time, and nothing here feeds the evidence document. They are not a forecast.
A number that cannot be measured is null with the reason, never zero and never filled in.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.routes.market_data import get_market_data_service
from trading_platform.api.utc import UtcDatetime
from trading_platform.auth.dependencies import require_owner
from trading_platform.db.models.user import User
from trading_platform.marketdata.enums import SessionPolicy
from trading_platform.marketdata.query_service import MarketDataQueryService
from trading_platform.news.event_outcomes import (
    BASELINE_WINDOWS,
    NS,
    Outcomes,
    Reading,
    Reason,
    Response,
    compute_outcomes,
)
from trading_platform.news.event_queries import (
    instrument_ids_for,
    linked,
    linked_through_issuer_of,
)
from trading_platform.news.models import EventEntityLink, MarketEvent

router = APIRouter(tags=["event-outcomes"])

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
LOOK_BACK = timedelta(hours=BASELINE_WINDOWS)  # bars before the event, for the baseline
LOOK_AHEAD = timedelta(days=8)  # a long weekend's delay to entry, plus the day measured
DEFINITIONS = (
    "Entry is the open of the first bar that starts at or after the moment this system first knew "
    "of the event; the delay is reported.",
    "A return is the close of the last bar that ended by entry plus the horizon, over the entry "
    "price, minus one. Missing bars are never filled in; a horizon with no bar near it, or shorter "
    "than the bars, is not measured.",
    "Excursions are for a long position over the 24 hours after entry (a short's are the mirror).",
    "Volume and volatility response are the hour after entry over the median of the up to 24 hours "
    "before entry that have bars, with no seasonal adjustment.",
    "These are outcomes of the past after the event, not a forecast, and not available to a "
    "decision made when the event became known.",
)


class ReadingOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: float | None
    reason: Reason | None


class EntryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: UtcDatetime
    # the entry bar's open as a plain decimal string: exact, no exponent, no trailing zeros
    price: str
    # how long after the event was known the first tradable bar began (a weekend is days)
    delay_seconds: float


class HorizonOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    seconds: int
    result: ReadingOut
    # when the bar whose close was used ended
    price_at: UtcDatetime | None


class ExcursionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    window_seconds: int
    max_favorable: ReadingOut
    max_adverse: ReadingOut
    bars: int
    # how much of the window the bars cover; less than the window means the answer is partial
    covered_seconds: float
    complete: bool


class ResponseOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ratio: ReadingOut
    event_value: float | None
    baseline_value: float | None
    baseline_windows: int


class SourceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str
    feed_id: str
    quality: str


class EventOutcomesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: uuid.UUID
    instrument_id: uuid.UUID
    timeframe_seconds: int
    # when this system first knew of the event: the anchor of every number below
    anchor: UtcDatetime
    # whether the event is tied to this instrument (directly, or through its issuer) as of now
    event_is_linked_to_instrument: bool
    source: SourceOut | None
    unavailable_reason: str | None
    bars_used: int
    # more bars existed than one request returns: the later horizons may be cut short
    bars_truncated: bool
    entry: EntryOut | None
    entry_reason: Reason | None
    horizons: list[HorizonOut]
    excursion: ExcursionOut | None
    volume_response: ResponseOut
    volatility_response: ResponseOut
    definitions: list[str]


def _ns(moment: datetime) -> int:
    return ((moment - EPOCH) // timedelta(microseconds=1)) * 1000


def _at(ns: int) -> datetime:
    return EPOCH + timedelta(microseconds=ns // 1000)


def _reading(reading: Reading) -> ReadingOut:
    return ReadingOut(value=reading.value, reason=reading.reason)


def _response(response: Response) -> ResponseOut:
    return ResponseOut(
        ratio=_reading(response.ratio),
        event_value=response.event_value,
        baseline_value=response.baseline_value,
        baseline_windows=response.baseline_windows,
    )


def _out(
    outcomes: Outcomes,
) -> tuple[EntryOut | None, list[HorizonOut], ExcursionOut | None, ResponseOut, ResponseOut]:
    entry = (
        EntryOut(
            start=_at(outcomes.entry.start_ns),
            price=format(outcomes.entry.price.normalize(), "f"),
            delay_seconds=outcomes.entry.delay_seconds,
        )
        if outcomes.entry
        else None
    )
    horizons = [
        HorizonOut(
            label=h.label,
            seconds=h.seconds,
            result=_reading(h.result),
            price_at=_at(h.price_at_ns) if h.price_at_ns is not None else None,
        )
        for h in outcomes.horizons
    ]
    excursion = (
        ExcursionOut(
            window_seconds=outcomes.excursion.window_seconds,
            max_favorable=_reading(outcomes.excursion.max_favorable),
            max_adverse=_reading(outcomes.excursion.max_adverse),
            bars=outcomes.excursion.bars,
            covered_seconds=outcomes.excursion.covered_seconds,
            complete=outcomes.excursion.complete,
        )
        if outcomes.excursion
        else None
    )
    return entry, horizons, excursion, _response(outcomes.volume), _response(outcomes.volatility)


@router.get("/events/{event_id}/price-outcomes", response_model=EventOutcomesResponse)
async def get_price_outcomes(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    market: Annotated[MarketDataQueryService, Depends(get_market_data_service)],
    event_id: uuid.UUID,
    instrument_id: uuid.UUID,
    timeframe_seconds: Annotated[int, Query(ge=1, le=86400 * 7)] = 60,
    session_policy: SessionPolicy = SessionPolicy.REGULAR_ONLY,
) -> EventOutcomesResponse:
    """How the instrument's price responded to the event, from the stored bars of one timeframe."""

    event = await session.get(MarketEvent, event_id)
    if event is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Event not found.")
    resolved = await instrument_ids_for(session, instrument_id)
    if resolved is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Instrument not found.")
    canonical, _redirected, ids = resolved
    tied = await session.scalar(
        select(MarketEvent.event_id).where(
            MarketEvent.event_id == event_id,
            or_(
                linked(EventEntityLink.instrument_id, ids, None),
                linked_through_issuer_of(ids, None),
            ),
        )
    )
    anchor = event.first_public_observed_at
    anchor_ns = _ns(anchor)
    result = await market.get_bars(
        canonical,
        timeframe_seconds=timeframe_seconds,
        start_ns=anchor_ns - int(LOOK_BACK.total_seconds()) * NS,
        end_ns=anchor_ns + int(LOOK_AHEAD.total_seconds()) * NS,
        session_policy=session_policy,
        limit=20000,
    )
    outcomes = compute_outcomes(anchor_ns, result.bars, timeframe_seconds)
    entry, horizons, excursion, volume, volatility = _out(outcomes)
    return EventOutcomesResponse(
        event_id=event_id,
        instrument_id=canonical,
        timeframe_seconds=timeframe_seconds,
        anchor=anchor,
        event_is_linked_to_instrument=tied is not None,
        source=(
            SourceOut(
                provider_id=result.source.provider_id,
                feed_id=result.source.feed_id,
                quality=result.source.quality.value,
            )
            if result.source
            else None
        ),
        unavailable_reason=result.unavailable_reason,
        bars_used=len(result.bars),
        bars_truncated=result.truncated,
        entry=entry,
        entry_reason=outcomes.entry_reason,
        horizons=horizons,
        excursion=excursion,
        volume_response=volume,
        volatility_response=volatility,
        definitions=list(DEFINITIONS),
    )
