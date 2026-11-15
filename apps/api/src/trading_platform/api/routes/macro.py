"""Macro releases with their surprises, read only (M9.23). Owner-only.

``GET /api/v1/macro-releases?series_key=`` lists the releases of one series, newest first, each with
the actual, the previous value and its revision, the consensus (a separate source's forecast, with
its provider) and, only when they can be compared, the surprise and the standardized surprise. When
they cannot, the reason is said in a closed list: a missing number is never a zero.

Point in time (M9.14): ``as_of`` shows what had been recorded by then. A value revised later is the
old value earlier, and a consensus written down after its release is shown but gives no surprise.
Values are decimals sent as text, so no rounding happens on the way.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.api.utc import UtcDatetime
from trading_platform.auth.dependencies import require_owner
from trading_platform.db.models.user import User
from trading_platform.news.macro import (
    MIN_HISTORY,
    MacroReason,
    Point,
    Release,
    releases,
    series_keys,
)

router = APIRouter(tags=["macro"])

DEFAULT_LIMIT = 24
MAX_LIMIT = 120
NOTE = (
    "A consensus is a forecast from a separate source, written down by a person before the "
    "release. A surprise is the actual minus that consensus, and exists only when both are for "
    "the same period, unit and seasonal adjustment and the consensus was on record when the "
    f"number came out; the standardized surprise needs {MIN_HISTORY} earlier surprises of the "
    "same series. Otherwise the reason is given and no number is. Times are UTC."
)


class MacroValueOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str  # a decimal, as text
    period: str
    release_time: UtcDatetime
    # when this system recorded it: the earliest a view can show it
    observed_at: UtcDatetime
    source_name: str
    source_url: str | None
    news_id: uuid.UUID | None
    origin: str


class MacroSurpriseOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str | None
    reason: MacroReason | None


class MacroStandardizedOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str | None
    reason: MacroReason | None
    # how many earlier surprises of the series it was measured against
    history: int


class MacroReleaseOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series_key: str
    release_period: str
    release_time: UtcDatetime
    unit: str
    seasonal_adjustment: str
    actual: MacroValueOut
    previous: MacroValueOut | None
    revised_previous: MacroValueOut | None
    # a separate source's forecast; shown even when it cannot be used (and then says why)
    consensus: MacroValueOut | None
    surprise: MacroSurpriseOut
    standardized: MacroStandardizedOut


class MacroReleasesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series_key: str
    releases: list[MacroReleaseOut]
    as_of: UtcDatetime | None
    note: str = NOTE


class MacroSeriesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series: list[str]


def value_out(point: Point) -> MacroValueOut:
    return MacroValueOut(
        value=format(point.value.normalize(), "f"),
        period=point.period,
        release_time=point.release_time,
        observed_at=point.observed_at,
        source_name=point.source_name,
        source_url=point.source_url,
        news_id=point.news_id,
        origin=point.origin,
    )


def _maybe_value(point: Point | None) -> MacroValueOut | None:
    return None if point is None else value_out(point)


def _text(number: Decimal | None) -> str | None:
    return None if number is None else format(number.normalize(), "f")


def release_out(release: Release) -> MacroReleaseOut:
    return MacroReleaseOut(
        series_key=release.series_key,
        release_period=release.release_period,
        release_time=release.release_time,
        unit=release.actual.unit,
        seasonal_adjustment=release.actual.seasonal_adjustment,
        actual=value_out(release.actual),
        previous=_maybe_value(release.previous),
        revised_previous=_maybe_value(release.revised_previous),
        consensus=_maybe_value(release.consensus),
        surprise=MacroSurpriseOut(
            value=_text(release.surprise.value), reason=release.surprise.reason
        ),
        standardized=MacroStandardizedOut(
            value=_text(release.standardized.value),
            reason=release.standardized.reason,
            history=release.standardized.history,
        ),
    )


@router.get("/macro-series", response_model=MacroSeriesResponse)
async def list_series(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> MacroSeriesResponse:
    return MacroSeriesResponse(series=await series_keys(session))


@router.get("/macro-releases", response_model=MacroReleasesResponse)
async def list_releases(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    series_key: Annotated[str, Query(min_length=1, max_length=100)],
    as_of: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> MacroReleasesResponse:
    if as_of is not None and as_of.tzinfo is None:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "`as_of` must include a time zone.")
    found = await releases(session, series_key, as_of)
    if not found and series_key not in await series_keys(session):
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "No such series.")
    return MacroReleasesResponse(
        series_key=series_key,
        releases=[release_out(r) for r in found[:limit]],
        as_of=as_of,
    )
