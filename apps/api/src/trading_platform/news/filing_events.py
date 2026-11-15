"""SEC filings as news items and events (M9.5, M9.19, M9.42 steps 12-13, 21).

M8 fetches and parses filings and keeps one company event per filing. M9 wraps each in an *event
envelope* so a filing appears in the news feed beside everything else, with the company and
instrument it concerns:

* a NEWS ITEM from the ``sec_filings`` source, identified by the accession number, published at the
  regulator's acceptance time, with the filing's own URL
* a MARKET EVENT of type ``REGULATORY_FILING`` (the filing is the event; the item is its record)
* LINKS from the event to the issuer, tied by the CIK the filing itself carries (an explicit source
  identifier, the first and strongest rung of M9.19), and to the instrument when the issuer has
  exactly one that was valid on the day (our own registry, the second rung)

Nothing here fetches anything and nothing is guessed: a filing whose issuer has no CIK is not an SEC
event (M8 does not create one), and an issuer with several live instruments is linked as an issuer
only, because choosing one would be the naive match the spec forbids.

Availability. The item is first observed when this system first knew of the filing:
``max(accepted_at, observed_at)`` of the company event, the same moment M8 makes the filing's facts
knowable (ADR-0025), not the moment this bridge happens to run. A filing M8 imported in bulk later
is therefore knowable only from the import (ADR-0029). Running the bridge again changes nothing; a
corrected event adds a revision of the item at the time of the correction.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.fundamentals.events import EVENT_TYPE_FILING, SEC
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.fundamentals.models import CompanyEventRow
from trading_platform.instruments.enums import IssuerIdentifierType, RelationshipType
from trading_platform.instruments.models import Issuer, IssuerIdentifier, IssuerInstrumentLink
from trading_platform.news.derived import SEC_FILINGS, ensure_derived_source
from trading_platform.news.ingestion import Fetch, IncomingItem, Outcome, observe_item
from trading_platform.news.models import (
    EventEntityLink,
    MarketEvent,
    MarketEventNews,
    NewsItem,
)
from trading_platform.news.taxonomy import TAXONOMY_VERSION, Confidence, EventType, LinkMethod

RESOLVER_VERSION = "filing-bridge-1"
# the form type the SEC itself stamps on a filing is the structure that makes it a filing event
FILING_RULE = "sec.form_type"
_NAMESPACE = uuid.UUID("2c4f9a61-7d03-4b58-a1e6-90b3c5d71f28")


@dataclass(frozen=True)
class BridgeResult:
    items_new: int
    items_revised: int
    items_unchanged: int
    events_created: int
    links_created: int


def event_id_for(accession: str) -> uuid.UUID:
    """Stable, so the same filing is the same event on every machine and every run."""

    return uuid.uuid5(_NAMESPACE, f"{EventType.REGULATORY_FILING.value}|{accession}")


def link_id_for(event_id: uuid.UUID, entity_type: str, entity_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, f"{event_id}|{entity_type}|{entity_id}")


def _form(event: CompanyEventRow) -> str:
    payload = event.payload or {}
    form = payload.get("form")
    return str(form) if form else (event.title or "filing")


def describe(event: CompanyEventRow, legal_name: str) -> tuple[str, str | None]:
    """The headline and snippet for a filing: made from our own records, not from publisher text,
    and said so by the source's name ("SEC filings")."""

    title = f"{legal_name} filed {_form(event)}"
    parts: list[str] = []
    if event.summary:
        parts.append(event.summary)
    if event.effective_date is not None:
        parts.append(f"period ending {event.effective_date.isoformat()}")
    return title, "; ".join(parts) or None


def available_at(event: CompanyEventRow) -> datetime:
    """When this system could first have known of the filing."""

    if event.occurred_at is not None and event.occurred_at > event.observed_at:
        return event.occurred_at
    return event.observed_at


def _envelope(event: CompanyEventRow, cik: str) -> bytes:
    payload = event.payload or {}
    body: dict[str, Any] = {
        "source": SEC,
        "accession": event.source_event_id,
        "cik": cik,
        "form": _form(event),
        "accepted_at": None if event.occurred_at is None else event.occurred_at.isoformat(),
        "first_observed_at": event.observed_at.isoformat(),
        "url": event.source_url,
        "items": payload.get("items"),
        "period_end": None if event.effective_date is None else event.effective_date.isoformat(),
    }
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


async def instrument_on(
    session: AsyncSession, issuer_id: uuid.UUID, day: date
) -> tuple[uuid.UUID | None, int]:
    """The one instrument the issuer issued on ``day`` and how many there were. With none or several
    there is no honest choice, so the instrument is None."""

    found = set(
        (
            await session.execute(
                select(IssuerInstrumentLink.instrument_id).where(
                    IssuerInstrumentLink.issuer_id == issuer_id,
                    IssuerInstrumentLink.relationship_type == RelationshipType.ISSUER.value,
                    or_(
                        IssuerInstrumentLink.valid_from.is_(None),
                        IssuerInstrumentLink.valid_from <= day,
                    ),
                    or_(
                        IssuerInstrumentLink.valid_to.is_(None),
                        IssuerInstrumentLink.valid_to >= day,
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    return (next(iter(found)) if len(found) == 1 else None), len(found)


async def bridge_filing_events(
    session: AsyncSession,
    store: RawArtifactStore,
    *,
    now: datetime,
    issuer_id: uuid.UUID | None = None,
) -> BridgeResult:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    await ensure_derived_source(session, SEC_FILINGS)
    conditions = [
        CompanyEventRow.source == SEC,
        CompanyEventRow.event_type == EVENT_TYPE_FILING,
    ]
    if issuer_id is not None:
        conditions.append(CompanyEventRow.issuer_id == issuer_id)
    events = (
        (
            await session.execute(
                select(CompanyEventRow).where(*conditions).order_by(CompanyEventRow.observed_at)
            )
        )
        .scalars()
        .all()
    )
    issuer_ids = {e.issuer_id for e in events}
    names = {
        i.issuer_id: i.legal_name
        for i in (await session.execute(select(Issuer).where(Issuer.issuer_id.in_(issuer_ids))))
        .scalars()
        .all()
    }
    ciks = {
        row.issuer_id: row.id_value
        for row in (
            await session.execute(
                select(IssuerIdentifier).where(
                    IssuerIdentifier.issuer_id.in_(issuer_ids),
                    IssuerIdentifier.id_type == IssuerIdentifierType.SEC_CIK.value,
                )
            )
        )
        .scalars()
        .all()
    }

    new = revised = unchanged = created_events = created_links = 0
    for event in events:
        cik = ciks.get(event.issuer_id)
        if cik is None:
            continue  # not an issuer the SEC identified: nothing to tie the filing to explicitly
        title, summary = describe(event, names[event.issuer_id])
        existing = (
            await session.execute(
                select(NewsItem).where(
                    NewsItem.source_id == SEC_FILINGS.source_id,
                    NewsItem.source_item_id == event.source_event_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None and (existing.title, existing.summary) == (title, summary):
            unchanged += 1
            news_id = existing.news_id
            first_seen = existing.first_observed_at
        else:
            # a first sight is when the system first knew; a correction is seen now
            fetched_at = (
                available_at(event) if existing is None else max(now, existing.last_observed_at)
            )
            result = await observe_item(
                session,
                store,
                SEC_FILINGS.source_id,
                IncomingItem(
                    title=title,
                    source_item_id=event.source_event_id,
                    url=event.source_url,
                    summary=summary,
                    language="en",
                    published_at=None
                    if event.occurred_at is None
                    else event.occurred_at.isoformat(),
                ),
                Fetch(
                    fetched_url=event.source_url,
                    fetched_at=fetched_at,
                    http_status=200,
                    payload=_envelope(event, cik),
                    content_type="application/json",
                ),
                record_unchanged=False,
            )
            news_id = result.news_id
            new += result.outcome is Outcome.NEW
            revised += result.outcome is Outcome.REVISED
            unchanged += result.outcome is Outcome.UNCHANGED
            first_seen = (await session.get(NewsItem, news_id)).first_observed_at  # type: ignore[union-attr]

        market_event_id = event_id_for(event.source_event_id)
        market_event = await session.get(MarketEvent, market_event_id)
        if market_event is None:
            session.add(
                MarketEvent(
                    event_id=market_event_id,
                    event_type=EventType.REGULATORY_FILING.value,
                    event_time=event.occurred_at,
                    first_public_observed_at=first_seen,
                    confidence=Confidence.STRUCTURED_PRIMARY.value,
                    primary_source_news_id=news_id,
                    classification_rule=FILING_RULE,
                    taxonomy_version=TAXONOMY_VERSION,
                )
            )
            session.add(MarketEventNews(event_id=market_event_id, news_id=news_id))
            await session.flush()
            created_events += 1
        elif market_event.event_time != event.occurred_at:
            market_event.event_time = event.occurred_at  # the regulator corrected the time

        wanted: list[tuple[str, uuid.UUID, str, str]] = [
            ("ISSUER", event.issuer_id, LinkMethod.EXPLICIT_SOURCE_ID.value, f"CIK {cik}")
        ]
        instrument, _count = await instrument_on(
            session, event.issuer_id, (event.occurred_at or event.observed_at).date()
        )
        if instrument is not None:
            wanted.append(
                (
                    "INSTRUMENT",
                    instrument,
                    LinkMethod.CANONICAL_REGISTRY.value,
                    "issuer_instrument_links",
                )
            )
        for entity_type, entity_id, method, matched in wanted:
            link_id = link_id_for(market_event_id, entity_type, entity_id)
            column = (
                EventEntityLink.issuer_id
                if entity_type == "ISSUER"
                else EventEntityLink.instrument_id
            )
            # a person may already have linked this entity (the registry learned of it later): their
            # live link stands and a second one for the same entity is not made
            already_live = (
                await session.execute(
                    select(EventEntityLink.link_id).where(
                        EventEntityLink.event_id == market_event_id,
                        column == entity_id,
                        EventEntityLink.retracted_at.is_(None),
                    )
                )
            ).first()
            if already_live is None and await session.get(EventEntityLink, link_id) is None:
                session.add(
                    EventEntityLink(
                        link_id=link_id,
                        event_id=market_event_id,
                        entity_type=entity_type,
                        issuer_id=entity_id if entity_type == "ISSUER" else None,
                        instrument_id=entity_id if entity_type == "INSTRUMENT" else None,
                        method=method,
                        matched_value=matched,
                        resolver_version=RESOLVER_VERSION,
                    )
                )
                created_links += 1
        await session.flush()
    return BridgeResult(new, revised, unchanged, created_events, created_links)


__all__ = ["BridgeResult", "bridge_filing_events", "describe", "event_id_for", "instrument_on"]
