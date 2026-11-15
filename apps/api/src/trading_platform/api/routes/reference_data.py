"""``/api/v1/reference-data`` (M4.78): official reference series, kept OUT of the price namespace.

ECB reference rates and Treasury par yields are dated reference values. They are never OHLC bars
and never a live price, so they live here and not under ``/market-data``. Owner-only, read-only.
Values are decimal strings; ``source_available_at`` is null unless the source says when a value
became available (never a guessed publication time).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.auth.dependencies import require_owner
from trading_platform.db.models.user import User
from trading_platform.marketdata.db_models import ReferenceSeries
from trading_platform.marketdata.reference import read_observations

router = APIRouter(prefix="/reference-data", tags=["reference-data"])


class SeriesOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series_id: uuid.UUID
    provider_id: str
    series_key: str
    display_name: str
    semantic_kind: str
    frequency: str
    unit: str
    quality: str


class SeriesListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series: list[SeriesOut]


class ObservationOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observation_date: date
    value: str
    revision: int
    first_seen_at: datetime
    last_seen_at: datetime
    source_available_at: datetime | None
    quality: str


class ObservationsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series: SeriesOut
    observations: list[ObservationOut]
    note: str = (
        "Dated reference values, not market prices: not usable as an execution or live price."
    )


def _series(row: ReferenceSeries) -> SeriesOut:
    return SeriesOut(
        series_id=row.series_id,
        provider_id=row.provider_id,
        series_key=row.series_key,
        display_name=row.display_name,
        semantic_kind=row.semantic_kind,
        frequency=row.frequency,
        unit=row.unit,
        quality=row.quality,
    )


@router.get("/series", response_model=SeriesListResponse)
async def list_series(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    provider_id: Annotated[str | None, Query(max_length=64)] = None,
) -> SeriesListResponse:
    query = select(ReferenceSeries).order_by(
        ReferenceSeries.provider_id, ReferenceSeries.series_key
    )
    if provider_id:
        query = query.where(ReferenceSeries.provider_id == provider_id)
    rows = (await session.execute(query)).scalars().all()
    return SeriesListResponse(series=[_series(r) for r in rows])


@router.get("/series/{series_id}/observations", response_model=ObservationsResponse)
async def series_observations(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    series_id: uuid.UUID,
    start: date | None = None,
    end: date | None = None,
    as_known_at: datetime | None = None,
) -> ObservationsResponse:
    if start and end and start > end:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`start` must not be after `end`.")
    if as_known_at is not None and as_known_at.tzinfo is None:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`as_known_at` must include a time zone.")
    series = await session.get(ReferenceSeries, series_id)
    if series is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Reference series not found.")
    rows = await read_observations(
        session, series_id, start=start, end=end, as_known_at=as_known_at
    )
    return ObservationsResponse(
        series=_series(series),
        observations=[
            ObservationOut(
                observation_date=r.observation_date,
                value=format(r.value, "f"),
                revision=r.revision,
                first_seen_at=r.first_seen_at,
                last_seen_at=r.last_seen_at,
                source_available_at=r.source_available_at,
                quality=r.quality,
            )
            for r in rows
        ],
    )
