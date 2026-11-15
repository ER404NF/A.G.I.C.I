"""Symbol resolution and instrument details (M3.11.7).

``resolve_symbol`` is THE way code (the AI/strategy compiler included) turns text into
an ``instrument_id``: "an LLM may never invent an ``instrument_id``". It never guesses:
more than one active match is ``AMBIGUOUS`` with every candidate returned, an inactive-only
match is ``INACTIVE`` (not silently RESOLVED), and no match is ``NOT_FOUND``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.instruments.enums import AliasType, InstrumentType, LifecycleStatus
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentIdentifier,
    InstrumentRedirect,
    InstrumentSearchAlias,
    InstrumentSearchDocument,
    InstrumentStatusEvent,
    Issuer,
    IssuerIdentifier,
    IssuerInstrumentLink,
    ProviderInstrument,
    Venue,
)
from trading_platform.instruments.search import normalize_symbol_text

_ACTIVE = LifecycleStatus.ACTIVE.value
_MAX_CANDIDATES = 20


class ResolutionState(StrEnum):
    RESOLVED = "RESOLVED"
    AMBIGUOUS = "AMBIGUOUS"
    NOT_FOUND = "NOT_FOUND"
    INACTIVE = "INACTIVE"


@dataclass(frozen=True)
class Candidate:
    instrument_id: uuid.UUID
    symbol: str
    name: str
    instrument_type: str
    market_mic: str | None
    lifecycle_status: str


@dataclass(frozen=True)
class ResolutionResult:
    state: ResolutionState
    instrument_id: uuid.UUID | None = None
    candidates: tuple[Candidate, ...] = ()


async def resolve_symbol(
    session: AsyncSession,
    symbol: str,
    *,
    market_mic: str | None = None,
    instrument_type: InstrumentType | None = None,
    as_of: date | None = None,
) -> ResolutionResult:
    """``as_of`` answers "who was ``symbol`` on that date?" (point-in-time, M3.9): aliases are
    matched by their validity window (former symbols included) and the instrument's CURRENT
    lifecycle is irrelevant, so a since-renamed instrument still resolves for its old period."""

    key = normalize_symbol_text(symbol)
    if not key:
        return ResolutionResult(ResolutionState.NOT_FOUND)
    if as_of is not None:
        return await _resolve_as_of(session, key, as_of, market_mic, instrument_type)

    # Candidate ids come from the indexed search projection (exact key on the primary
    # symbol or any alias), then every candidate is re-read from the CANONICAL tables, so
    # lifecycle/venue/type are never taken from the projection. A brand-new instrument is
    # invisible here until the projection is rebuilt (part of every import, M3.20 step 12).
    ids = set(
        (
            await session.execute(
                select(InstrumentSearchDocument.instrument_id).where(
                    InstrumentSearchDocument.normalized_symbol == key
                )
            )
        ).scalars()
    ) | set(
        (
            await session.execute(
                select(InstrumentSearchAlias.instrument_id).where(
                    InstrumentSearchAlias.normalized_alias == key,
                    InstrumentSearchAlias.alias_type != AliasType.FORMER_SYMBOL.value,
                )
            )
        ).scalars()
    )
    if not ids:
        return ResolutionResult(ResolutionState.NOT_FOUND)

    statement = (
        select(Instrument, Venue.mic)
        .outerjoin(Venue, Venue.venue_id == Instrument.primary_venue_id)
        .where(Instrument.instrument_id.in_(ids))
    )
    if market_mic:
        statement = statement.where(Venue.mic == market_mic.upper())
    if instrument_type:
        statement = statement.where(Instrument.instrument_type == instrument_type.value)

    candidates = [
        Candidate(
            instrument.instrument_id,
            instrument.display_symbol,
            instrument.display_name,
            instrument.instrument_type,
            mic,
            instrument.lifecycle_status,
        )
        for instrument, mic in (await session.execute(statement)).all()
    ]
    candidates.sort(key=lambda c: (c.market_mic or "", c.symbol, str(c.instrument_id)))

    active = [c for c in candidates if c.lifecycle_status == _ACTIVE]
    if len(active) == 1:
        return ResolutionResult(ResolutionState.RESOLVED, active[0].instrument_id, tuple(active))
    if len(active) > 1:
        return ResolutionResult(ResolutionState.AMBIGUOUS, None, tuple(active[:_MAX_CANDIDATES]))
    if candidates:
        return ResolutionResult(
            ResolutionState.INACTIVE,
            candidates[0].instrument_id if len(candidates) == 1 else None,
            tuple(candidates[:_MAX_CANDIDATES]),
        )
    return ResolutionResult(ResolutionState.NOT_FOUND)


async def _resolve_as_of(
    session: AsyncSession,
    key: str,
    as_of: date,
    market_mic: str | None,
    instrument_type: InstrumentType | None,
) -> ResolutionResult:
    ids = set(
        (
            await session.execute(
                select(InstrumentSearchAlias.instrument_id).where(
                    InstrumentSearchAlias.normalized_alias == key
                )
            )
        ).scalars()
    ) | set(
        (
            await session.execute(
                select(InstrumentSearchDocument.instrument_id).where(
                    InstrumentSearchDocument.normalized_symbol == key
                )
            )
        ).scalars()
    )
    if not ids:
        return ResolutionResult(ResolutionState.NOT_FOUND)

    rows = (
        await session.execute(
            select(InstrumentAlias.instrument_id, InstrumentAlias.alias_value).where(
                InstrumentAlias.instrument_id.in_(ids),
                (InstrumentAlias.valid_from.is_(None)) | (InstrumentAlias.valid_from <= as_of),
                (InstrumentAlias.valid_to.is_(None)) | (InstrumentAlias.valid_to > as_of),
            )
        )
    ).all()
    matching = {iid for iid, value in rows if normalize_symbol_text(value) == key}
    if not matching:
        return ResolutionResult(ResolutionState.NOT_FOUND)

    statement = (
        select(Instrument, Venue.mic)
        .outerjoin(Venue, Venue.venue_id == Instrument.primary_venue_id)
        .where(Instrument.instrument_id.in_(matching))
    )
    if market_mic:
        statement = statement.where(Venue.mic == market_mic.upper())
    if instrument_type:
        statement = statement.where(Instrument.instrument_type == instrument_type.value)
    candidates = [
        Candidate(
            instrument.instrument_id,
            instrument.display_symbol,
            instrument.display_name,
            instrument.instrument_type,
            mic,
            instrument.lifecycle_status,
        )
        for instrument, mic in (await session.execute(statement)).all()
    ]
    candidates.sort(key=lambda c: (c.market_mic or "", c.symbol, str(c.instrument_id)))
    if len(candidates) == 1:
        return ResolutionResult(
            ResolutionState.RESOLVED, candidates[0].instrument_id, tuple(candidates)
        )
    if candidates:
        return ResolutionResult(
            ResolutionState.AMBIGUOUS, None, tuple(candidates[:_MAX_CANDIDATES])
        )
    return ResolutionResult(ResolutionState.NOT_FOUND)


# -- details ---------------------------------------------------------------------------
@dataclass(frozen=True)
class AliasView:
    alias_type: str
    value: str
    valid_from: date | None
    valid_to: date | None
    is_primary: bool


@dataclass(frozen=True)
class IdentifierView:
    id_type: str
    value: str
    source_id: str


@dataclass(frozen=True)
class IssuerView:
    issuer_id: uuid.UUID
    legal_name: str
    identifiers: tuple[IdentifierView, ...]


@dataclass(frozen=True)
class VenueView:
    mic: str | None
    name: str
    country_code: str | None
    lifecycle_status: str


@dataclass(frozen=True)
class ProviderView:
    provider_id: str
    provider_symbol: str
    provider_status: str | None
    tradable: bool | None
    data_available: bool | None
    last_seen_at: datetime


@dataclass(frozen=True)
class InstrumentDetails:
    instrument_id: uuid.UUID
    symbol: str
    name: str
    instrument_type: str
    lifecycle_status: str
    test_instrument: bool
    currency: str | None
    venue: VenueView | None
    aliases: tuple[AliasView, ...]
    identifiers: tuple[IdentifierView, ...]
    issuers: tuple[IssuerView, ...]
    providers: tuple[ProviderView, ...]
    classification_source: str
    classification_confidence: float
    first_seen_at: datetime | None
    provenance_sources: tuple[str, ...]
    redirected_from: uuid.UUID | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)


async def get_instrument_details(
    session: AsyncSession, instrument_id: uuid.UUID
) -> InstrumentDetails | None:
    redirected_from: uuid.UUID | None = None
    instrument: Instrument | None
    # a redirect wins even while the retired row still exists (approved symbol change)
    redirect = await session.get(InstrumentRedirect, instrument_id)
    if redirect is not None:
        redirected_from = instrument_id
        instrument = await session.get(Instrument, redirect.new_instrument_id)
    else:
        instrument = await session.get(Instrument, instrument_id)
    if instrument is None:
        return None
    iid = instrument.instrument_id

    venue = (
        await session.get(Venue, instrument.primary_venue_id)
        if instrument.primary_venue_id
        else None
    )
    aliases = (
        await session.execute(
            select(InstrumentAlias)
            .where(InstrumentAlias.instrument_id == iid)
            .order_by(InstrumentAlias.is_primary.desc(), InstrumentAlias.alias_value)
        )
    ).scalars()
    identifiers = (
        await session.execute(
            select(InstrumentIdentifier).where(InstrumentIdentifier.instrument_id == iid)
        )
    ).scalars()
    issuer_rows = (
        await session.execute(
            select(Issuer)
            .join(IssuerInstrumentLink, IssuerInstrumentLink.issuer_id == Issuer.issuer_id)
            .where(IssuerInstrumentLink.instrument_id == iid)
        )
    ).scalars()
    issuers: list[IssuerView] = []
    for issuer in issuer_rows.all():
        ids = (
            await session.execute(
                select(IssuerIdentifier).where(IssuerIdentifier.issuer_id == issuer.issuer_id)
            )
        ).scalars()
        issuers.append(
            IssuerView(
                issuer.issuer_id,
                issuer.legal_name,
                tuple(IdentifierView(i.id_type, i.id_value, i.source_id) for i in ids.all()),
            )
        )
    providers = (
        await session.execute(
            select(ProviderInstrument)
            .where(ProviderInstrument.instrument_id == iid)
            .order_by(ProviderInstrument.provider_id, ProviderInstrument.provider_symbol)
        )
    ).scalars()
    events = (
        await session.execute(
            select(InstrumentStatusEvent.observed_at, InstrumentStatusEvent.source_id)
            .where(InstrumentStatusEvent.instrument_id == iid)
            .order_by(InstrumentStatusEvent.observed_at)
        )
    ).all()

    warnings: list[str] = []
    if instrument.lifecycle_status != _ACTIVE:
        warnings.append(f"LIFECYCLE_{instrument.lifecycle_status}")
    if instrument.test_instrument:
        warnings.append("TEST_INSTRUMENT")
    if instrument.instrument_type == InstrumentType.UNKNOWN.value:
        warnings.append("UNCLASSIFIED")

    return InstrumentDetails(
        instrument_id=iid,
        symbol=instrument.display_symbol,
        name=instrument.display_name,
        instrument_type=instrument.instrument_type,
        lifecycle_status=instrument.lifecycle_status,
        test_instrument=instrument.test_instrument,
        currency=instrument.currency,
        venue=(
            VenueView(venue.mic, venue.name, venue.country_code, venue.lifecycle_status)
            if venue
            else None
        ),
        aliases=tuple(
            AliasView(a.alias_type, a.alias_value, a.valid_from, a.valid_to, a.is_primary)
            for a in aliases.all()
        ),
        identifiers=tuple(
            IdentifierView(i.id_type, i.id_value, i.source_id) for i in identifiers.all()
        ),
        issuers=tuple(issuers),
        providers=tuple(
            ProviderView(
                p.provider_id,
                p.provider_symbol,
                p.provider_status,
                p.tradable,
                p.data_available,
                p.last_seen_at,
            )
            for p in providers.all()
        ),
        classification_source=instrument.classification_source,
        classification_confidence=float(instrument.classification_confidence),
        first_seen_at=events[0][0] if events else None,
        provenance_sources=tuple(sorted({source for _, source in events})),
        redirected_from=redirected_from,
        warnings=tuple(warnings),
    )


async def list_venues(session: AsyncSession) -> list[Venue]:
    return list(
        (await session.execute(select(Venue).order_by(Venue.mic, Venue.name))).scalars().all()
    )


async def get_venue(session: AsyncSession, mic: str) -> Venue | None:
    return (
        await session.execute(select(Venue).where(Venue.mic == mic.upper()))
    ).scalar_one_or_none()
