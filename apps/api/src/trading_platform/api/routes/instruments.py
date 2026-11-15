"""``GET /api/v1/instruments/search``, ``GET /api/v1/instruments/{id}``, ``/api/v1/venues``
(M3.11.6, M3.11.7).

Owner-only. Reads ONLY the local search projection: no provider is ever called in
the request path (M3.11). The response deliberately carries no price, change,
volume, indicator, prediction or P/L field (M3.11.6 forbidden list); the response
models below are the allowlist.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.api.dependencies import get_db
from trading_platform.api.errors import ApiError, ErrorCode
from trading_platform.auth.dependencies import require_owner
from trading_platform.db.models.user import User
from trading_platform.instruments.enums import InstrumentType, LifecycleStatus
from trading_platform.instruments.resolution import get_instrument_details, get_venue, list_venues
from trading_platform.instruments.search import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    MAX_QUERY_CHARS,
    InstrumentSearchService,
    SearchFilters,
)

router = APIRouter(prefix="/instruments", tags=["instruments"])


class PrimaryMarket(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mic: str | None
    country_code: str | None


class MatchOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str


class InstrumentSearchItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: uuid.UUID
    symbol: str
    name: str
    instrument_type: str
    primary_market: PrimaryMarket
    status: str
    provider_count: int
    test_instrument: bool
    match: MatchOut


class InstrumentSearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[InstrumentSearchItem]
    master_as_of: datetime | None
    # cursor pagination is not needed at the 100-result hard cap; the field is part of
    # the M3.11.6 contract and stays null until a page beyond the cap is required.
    next_cursor: str | None = None


def get_search_service(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> InstrumentSearchService:
    return InstrumentSearchService(session)


@router.get("/search", response_model=InstrumentSearchResponse)
async def search_instruments(
    _owner: Annotated[User, Depends(require_owner)],
    service: Annotated[InstrumentSearchService, Depends(get_search_service)],
    q: Annotated[str, Query(min_length=1, max_length=MAX_QUERY_CHARS)],
    asset_class: Annotated[InstrumentType | None, Query()] = None,
    market_mic: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9]{4}$")] = None,
    country: Annotated[str | None, Query(pattern=r"^[A-Za-z]{2}$")] = None,
    status: Annotated[LifecycleStatus | None, Query()] = None,
    include_inactive: bool = False,
    include_test: bool = False,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> InstrumentSearchResponse:
    filters = SearchFilters(
        instrument_types=frozenset({asset_class}) if asset_class else None,
        market_mic=market_mic.upper() if market_mic else None,
        country=country.upper() if country else None,
        status=status,
        include_inactive=include_inactive,
        include_test=include_test,
    )
    hits = await service.search(q, filters, limit)
    return InstrumentSearchResponse(
        items=[
            InstrumentSearchItem(
                instrument_id=hit.instrument_id,
                symbol=hit.primary_symbol,
                name=hit.display_name,
                instrument_type=hit.instrument_type,
                primary_market=PrimaryMarket(mic=hit.market_mic, country_code=hit.country_code),
                status=hit.lifecycle_status,
                provider_count=hit.provider_count,
                test_instrument=hit.test_instrument,
                match=MatchOut(kind=hit.kind.value),
            )
            for hit in hits
        ],
        master_as_of=await service.master_as_of(),
    )


# -- details ---------------------------------------------------------------------------
class VenueOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mic: str | None
    name: str
    country_code: str | None
    lifecycle_status: str


class AliasOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alias_type: str
    value: str
    valid_from: date | None
    valid_to: date | None
    is_primary: bool


class IdentifierOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id_type: str
    value: str
    source_id: str


class IssuerOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issuer_id: uuid.UUID
    legal_name: str
    identifiers: list[IdentifierOut]


class ProviderMappingOut(BaseModel):
    """Availability facts only. Never an endpoint, key or raw provider payload."""

    model_config = ConfigDict(extra="forbid")

    provider_id: str
    provider_symbol: str
    provider_status: str | None
    tradable: bool | None
    data_available: bool | None
    last_seen_at: datetime


class ProvenanceOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    classification_source: str
    classification_confidence: float
    first_seen_at: datetime | None
    sources: list[str]


class InstrumentDetailOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: uuid.UUID
    symbol: str
    name: str
    instrument_type: str
    status: str
    test_instrument: bool
    currency: str | None
    venue: VenueOut | None
    aliases: list[AliasOut]
    identifiers: list[IdentifierOut]
    issuers: list[IssuerOut]
    providers: list[ProviderMappingOut]
    provenance: ProvenanceOut
    redirected_from: uuid.UUID | None
    warnings: list[str]


@router.get("/{instrument_id}", response_model=InstrumentDetailOut)
async def instrument_details(
    instrument_id: uuid.UUID,
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> InstrumentDetailOut:
    details = await get_instrument_details(session, instrument_id)
    if details is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Instrument not found.")
    return InstrumentDetailOut(
        instrument_id=details.instrument_id,
        symbol=details.symbol,
        name=details.name,
        instrument_type=details.instrument_type,
        status=details.lifecycle_status,
        test_instrument=details.test_instrument,
        currency=details.currency,
        venue=VenueOut(**vars(details.venue)) if details.venue else None,
        aliases=[
            AliasOut(
                alias_type=a.alias_type,
                value=a.value,
                valid_from=a.valid_from,
                valid_to=a.valid_to,
                is_primary=a.is_primary,
            )
            for a in details.aliases
        ],
        identifiers=[
            IdentifierOut(id_type=i.id_type, value=i.value, source_id=i.source_id)
            for i in details.identifiers
        ],
        issuers=[
            IssuerOut(
                issuer_id=issuer.issuer_id,
                legal_name=issuer.legal_name,
                identifiers=[
                    IdentifierOut(id_type=i.id_type, value=i.value, source_id=i.source_id)
                    for i in issuer.identifiers
                ],
            )
            for issuer in details.issuers
        ],
        providers=[ProviderMappingOut(**vars(p)) for p in details.providers],
        provenance=ProvenanceOut(
            classification_source=details.classification_source,
            classification_confidence=details.classification_confidence,
            first_seen_at=details.first_seen_at,
            sources=list(details.provenance_sources),
        ),
        redirected_from=details.redirected_from,
        warnings=list(details.warnings),
    )


venues_router = APIRouter(prefix="/venues", tags=["venues"])


class VenueListOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    venues: list[VenueOut]


@venues_router.get("", response_model=VenueListOut)
async def venues(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> VenueListOut:
    return VenueListOut(
        venues=[
            VenueOut(
                mic=v.mic,
                name=v.name,
                country_code=v.country_code,
                lifecycle_status=v.lifecycle_status,
            )
            for v in await list_venues(session)
        ]
    )


@venues_router.get("/{mic}", response_model=VenueOut)
async def venue(
    _owner: Annotated[User, Depends(require_owner)],
    session: Annotated[AsyncSession, Depends(get_db)],
    mic: Annotated[str, Path(pattern=r"^[A-Za-z0-9]{4}$")],
) -> VenueOut:
    found = await get_venue(session, mic)
    if found is None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "Venue not found.")
    return VenueOut(
        mic=found.mic,
        name=found.name,
        country_code=found.country_code,
        lifecycle_status=found.lifecycle_status,
    )
