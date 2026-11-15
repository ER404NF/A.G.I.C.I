"""Correcting which company or instrument an event is about (M9.17 "correct entity link", M9.19).

The bridge ties a filing to a company by the identifier the filing carries and to an instrument by
the issuer registry, and both can still be wrong or incomplete: a registry that was missing an
instrument, a CIK mapped to the wrong issuer. A person corrects it here, with a note, and every
correction is audited.

Nothing is deleted. A wrong link is RETRACTED (``retracted_at`` and a note) so a view from before
the correction still shows what was believed then, and the right entity is linked as a new row that
is available only from the moment it was added. A retracted exact link is never recreated by the
bridge, because the bridge finds its row by its stable id.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.instruments.models import Instrument, Issuer
from trading_platform.news.event_queries import EXACT_METHODS
from trading_platform.news.models import EventEntityLink, MarketEvent
from trading_platform.news.taxonomy import LinkMethod

MAX_NOTE = 1000
MANUAL_RESOLVER_VERSION = "manual-1"


class LinkChangeError(ValueError):
    """The change was refused; nothing was written."""


@dataclass(frozen=True)
class LinkView:
    link_id: uuid.UUID
    entity_type: str
    entity_id: uuid.UUID
    method: str
    matched_value: str | None
    created_at: datetime
    retracted_at: datetime | None
    note: str | None
    retraction_note: str | None


def _note(text: str) -> str:
    note = text.strip()
    if not note:
        raise LinkChangeError("say why: a link change needs a note")
    if len(note) > MAX_NOTE:
        raise LinkChangeError(f"the note is {len(note)} characters; the limit is {MAX_NOTE}")
    return note


def _aware(now: datetime) -> None:
    if now.tzinfo is None:
        raise LinkChangeError("the time must include a time zone")


def available_at(link: EventEntityLink, event: MarketEvent) -> datetime:
    """When a link first existed: an exact rule's link is as old as the event, any other as old as
    its row (the same rule the point-in-time reads use)."""

    return event.first_public_observed_at if link.method in EXACT_METHODS else link.created_at


async def add_link(
    session: AsyncSession,
    event_id: uuid.UUID,
    *,
    issuer_id: uuid.UUID | None = None,
    instrument_id: uuid.UUID | None = None,
    note: str,
    now: datetime,
) -> EventEntityLink:
    """Record that a person checked and the event IS about this company or instrument."""

    _aware(now)
    if (issuer_id is None) == (instrument_id is None):
        raise LinkChangeError("name exactly one of an issuer and an instrument")
    reason = _note(note)
    event = await session.get(MarketEvent, event_id)
    if event is None:
        raise LinkChangeError(f"no event {event_id}")
    if now < event.first_public_observed_at:
        raise LinkChangeError("the event was not yet known at that time; a link cannot precede it")
    if issuer_id is not None:
        if await session.get(Issuer, issuer_id) is None:
            raise LinkChangeError(f"no issuer {issuer_id}")
        entity_type, column, entity = "ISSUER", EventEntityLink.issuer_id, issuer_id
    else:
        if instrument_id is None or await session.get(Instrument, instrument_id) is None:
            raise LinkChangeError(f"no instrument {instrument_id}")
        entity_type, column, entity = "INSTRUMENT", EventEntityLink.instrument_id, instrument_id
    live = (
        await session.execute(
            select(EventEntityLink.link_id).where(
                EventEntityLink.event_id == event_id,
                column == entity,
                EventEntityLink.retracted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if live is not None:
        raise LinkChangeError("the event is already linked to it")
    link = EventEntityLink(
        link_id=uuid.uuid4(),
        event_id=event_id,
        entity_type=entity_type,
        issuer_id=issuer_id,
        instrument_id=instrument_id,
        method=LinkMethod.MANUAL_REVIEW.value,
        matched_value=None,
        resolver_version=MANUAL_RESOLVER_VERSION,
        created_at=now,
        note=reason,
    )
    session.add(link)
    AuditRepository(session).add(
        build_audit_event(
            AuditEventName.NEWS_LINK_ADDED,
            occurred_at=now,
            outcome="success",
            severity="info",
            actor_type="cli",
            resource_type="market_event",
            resource_id=str(event_id),
            metadata={
                "link_id": str(link.link_id),
                "entity_type": entity_type,
                "entity_id": str(entity),
                "note": reason,
            },
        )
    )
    await session.flush()
    return link


async def retract_link(
    session: AsyncSession, link_id: uuid.UUID, *, note: str, now: datetime
) -> EventEntityLink:
    """Record that a link was wrong. The link stays on record, visible to a view before this."""

    _aware(now)
    reason = _note(note)
    link = (
        await session.execute(
            select(EventEntityLink).where(EventEntityLink.link_id == link_id).with_for_update()
        )
    ).scalar_one_or_none()
    if link is None:
        raise LinkChangeError(f"no link {link_id}")
    if link.retracted_at is not None:
        raise LinkChangeError("the link is already retracted")
    event = await session.get(MarketEvent, link.event_id)
    if event is None:  # a foreign key makes this impossible; fail loudly rather than guess
        raise LinkChangeError("the link's event is missing")
    existed_from = available_at(link, event)
    if now < existed_from:
        raise LinkChangeError(
            f"the link existed from {existed_from.isoformat()}; it cannot be retracted before that"
        )
    link.retracted_at = now
    link.retraction_note = reason
    entity = link.issuer_id or link.instrument_id
    AuditRepository(session).add(
        build_audit_event(
            AuditEventName.NEWS_LINK_RETRACTED,
            occurred_at=now,
            outcome="success",
            severity="info",
            actor_type="cli",
            resource_type="market_event",
            resource_id=str(link.event_id),
            metadata={
                "link_id": str(link.link_id),
                "entity_type": link.entity_type,
                "entity_id": str(entity),
                "method": link.method,
                "note": reason,
            },
        )
    )
    await session.flush()
    return link


async def links_of(session: AsyncSession, event_id: uuid.UUID) -> list[LinkView]:
    """Every link of an event, retracted ones included, oldest first."""

    rows = (
        (
            await session.execute(
                select(EventEntityLink)
                .where(EventEntityLink.event_id == event_id)
                .order_by(EventEntityLink.created_at, EventEntityLink.link_id)
            )
        )
        .scalars()
        .all()
    )
    return [
        LinkView(
            link_id=r.link_id,
            entity_type=r.entity_type,
            entity_id=(r.issuer_id or r.instrument_id),  # type: ignore[arg-type]
            method=r.method,
            matched_value=r.matched_value,
            created_at=r.created_at,
            retracted_at=r.retracted_at,
            note=r.note,
            retraction_note=r.retraction_note,
        )
        for r in rows
    ]
