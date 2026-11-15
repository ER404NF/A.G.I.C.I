"""Tying events to the companies and instruments their text names (M9.19, M9.42 step 22).

For each event made from a publisher's item, the item's FIRST version (headline and summary: what
was knowable when the event became available) is read against the alias registry and the listing
symbols in the instrument records, as of the day the event happened. Whatever the resolver is
sure of becomes a link; whatever it is not sure of becomes nothing.

A link found this way is as old as its own row, not as old as the event: the registry may have
learned the name after the event was published, and a view of the past must not show a tie nobody
here could have made yet (ADR-0040). Running this over history after adding a name therefore ties
the old events from now on, and the past views stay as they were.

Idempotent and respectful of people. An event already linked to an entity (live or retracted) is
left alone: a retracted link is a person's decision and is never recreated, and a person's own link
is never doubled. Events made from derived sources (the SEC filing bridge) are not read; the
bridge ties those by an identifier the filing carries.
"""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.instruments.enums import AliasType
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    IssuerInstrumentLink,
    Venue,
)
from trading_platform.news.derived import DERIVED_SOURCES
from trading_platform.news.entity_resolver import (
    RESOLVER_VERSION,
    AliasEntry,
    SymbolEntry,
    normalize,
    resolve,
)
from trading_platform.news.models import (
    EntityAlias,
    EventEntityLink,
    MarketEvent,
    NewsItem,
    NewsRevision,
)

# the aliases of an instrument that are a symbol on a market (not a search or display name)
SYMBOL_ALIAS_TYPES = (
    AliasType.LISTING_SYMBOL.value,
    AliasType.CQS_SYMBOL.value,
    AliasType.NASDAQ_SYMBOL.value,
    AliasType.FORMER_SYMBOL.value,
)


@dataclass
class ResolveReport:
    scanned: int = 0
    links_added: int = 0
    already_linked: int = 0
    rejections: Counter[str] = field(default_factory=Counter)
    added: list[tuple[uuid.UUID, str, uuid.UUID, str, str]] = field(default_factory=list)


async def load_aliases(session: AsyncSession) -> list[AliasEntry]:
    rows = (await session.execute(select(EntityAlias))).scalars().all()
    return [
        AliasEntry(
            alias_id=row.alias_id,
            entity_type=row.entity_type,
            entity_id=(row.issuer_id or row.instrument_id),  # type: ignore[arg-type]
            alias=row.alias,
            normalized=row.normalized_alias,
            ambiguous=row.ambiguous,
            valid_from=row.valid_from,
            valid_to=row.valid_to,
        )
        for row in rows
    ]


async def load_symbols(session: AsyncSession) -> list[SymbolEntry]:
    """Every listing symbol the instrument records hold, with the market's names and the issuers
    the instrument belonged to."""

    rows = (
        await session.execute(
            select(InstrumentAlias, Instrument.primary_venue_id)
            .join(Instrument, Instrument.instrument_id == InstrumentAlias.instrument_id)
            .where(InstrumentAlias.alias_type.in_(SYMBOL_ALIAS_TYPES))
        )
    ).all()
    venue_ids = {a.venue_id or primary for a, primary in rows if (a.venue_id or primary)}
    venues = {
        v.venue_id: v
        for v in (await session.execute(select(Venue).where(Venue.venue_id.in_(venue_ids))))
        .scalars()
        .all()
    }
    issuers: dict[uuid.UUID, list[tuple[uuid.UUID, date | None, date | None]]] = {}
    for link in (
        (
            await session.execute(
                select(IssuerInstrumentLink).where(
                    IssuerInstrumentLink.relationship_type == "ISSUER"
                )
            )
        )
        .scalars()
        .all()
    ):
        issuers.setdefault(link.instrument_id, []).append(
            (link.issuer_id, link.valid_from, link.valid_to)
        )
    entries: list[SymbolEntry] = []
    for alias, primary in rows:
        venue = venues.get(alias.venue_id or primary)  # type: ignore[arg-type]
        if venue is None:
            continue
        labels = {
            normalize(label)
            for label in (venue.acronym, venue.mic, venue.operating_mic, venue.name)
            if label
        }
        entries.append(
            SymbolEntry(
                instrument_id=alias.instrument_id,
                symbol=alias.alias_value.strip().upper(),
                venue_labels=frozenset(label for label in labels if label),
                valid_from=alias.valid_from,
                valid_to=alias.valid_to,
                issuers=tuple(issuers.get(alias.instrument_id, ())),
            )
        )
    return entries


def _day(event: MarketEvent) -> date:
    """The UTC day the event happened (or, with no time, was first seen)."""

    moment = event.event_time or event.first_public_observed_at
    return moment.astimezone(UTC).date()


async def resolve_events(
    session: AsyncSession, *, now: datetime, limit: int | None = None
) -> ResolveReport:
    """Read the first version of each publisher event's item and write the links it supports.
    ``limit`` reads only the newest events; everything is idempotent, so the rest can follow."""

    if now.tzinfo is None:
        raise ValueError("the time must include a time zone")
    aliases = await load_aliases(session)
    symbols = await load_symbols(session)
    report = ResolveReport()

    statement = (
        select(MarketEvent, NewsRevision.title, NewsRevision.summary)
        .join(NewsItem, NewsItem.news_id == MarketEvent.primary_source_news_id)
        .join(
            NewsRevision,
            (NewsRevision.news_id == NewsItem.news_id) & (NewsRevision.revision_number == 1),
        )
        .where(NewsItem.source_id.not_in(list(DERIVED_SOURCES)))
        .order_by(MarketEvent.first_public_observed_at.desc(), MarketEvent.event_id)
    )
    if limit is not None:
        statement = statement.limit(limit)
    events = (await session.execute(statement)).all()
    if not events:
        return report

    existing: dict[uuid.UUID, set[tuple[str, uuid.UUID]]] = {}
    for event_id, issuer_id, instrument_id in (
        await session.execute(
            select(
                EventEntityLink.event_id, EventEntityLink.issuer_id, EventEntityLink.instrument_id
            ).where(EventEntityLink.event_id.in_([e.event_id for e, _, _ in events]))
        )
    ).all():
        key = ("ISSUER", issuer_id) if issuer_id else ("INSTRUMENT", instrument_id)
        existing.setdefault(event_id, set()).add(key)  # type: ignore[arg-type]

    for event, title, summary in events:
        report.scanned += 1
        text = title if not summary else f"{title}\n{summary}"
        result = resolve(text, aliases, symbols, _day(event))
        for rejection in result.rejections:
            report.rejections[rejection.reason.value] += 1
        have = existing.setdefault(event.event_id, set())
        for candidate in result.candidates:
            key = (candidate.entity_type, candidate.entity_id)
            if key in have:
                report.already_linked += 1
                continue
            is_issuer = candidate.entity_type == "ISSUER"
            session.add(
                EventEntityLink(
                    link_id=uuid.uuid4(),
                    event_id=event.event_id,
                    entity_type=candidate.entity_type,
                    issuer_id=candidate.entity_id if is_issuer else None,
                    instrument_id=None if is_issuer else candidate.entity_id,
                    method=candidate.method,
                    matched_value=candidate.matched_value,
                    resolver_version=RESOLVER_VERSION,
                    # a tie read from text exists from when it was made, never from the event's own
                    # time, and never before the event was known
                    created_at=max(now, event.first_public_observed_at),
                )
            )
            have.add(key)
            report.links_added += 1
            report.added.append(
                (
                    event.event_id,
                    candidate.entity_type,
                    candidate.entity_id,
                    candidate.method,
                    candidate.matched_value,
                )
            )
    await session.flush()
    return report
