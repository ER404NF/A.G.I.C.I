"""The alias registry: the names a company or instrument goes by in text (M9.19, M9.33).

Which names tie a headline to a company is a judgement, so a person makes it and it is audited:
adding a name and ending a name each write an audit event in the same transaction. "Aliases ...
require effective dates" (M9.19), so a name carries the day it began to apply and, once it stops,
the last day it applied.

A name is never deleted. Ending it sets its last day and the row stays, because links it made cite
it by what was matched, and the doctor checks every such link against a row here.

The registry refuses the mistake M9.19 names ("never map ambiguous tokens such as ``CAT`` directly
to a stock"): a short run of capitals is the shape of a ticker, so it is refused as a plain name and
may be registered only as ``ambiguous``, which makes it link nothing unless the text also names the
same company some other way.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.instruments.models import Instrument, Issuer
from trading_platform.news.entity_resolver import MIN_ALIAS_LENGTH, looks_like_a_ticker, normalize
from trading_platform.news.models import EntityAlias
from trading_platform.news.taxonomy import ALIAS_KINDS

MAX_NAME = 200
MAX_BASIS = 1000


class AliasError(ValueError):
    """The change was refused; nothing was written."""


def _aware(now: datetime) -> None:
    if now.tzinfo is None:
        raise AliasError("the time must include a time zone")


def _basis(text: str) -> str:
    basis = text.strip()
    if not basis:
        raise AliasError("say where the name comes from: a name needs a basis")
    if len(basis) > MAX_BASIS:
        raise AliasError(f"the basis is {len(basis)} characters; the limit is {MAX_BASIS}")
    return basis


async def add_alias(
    session: AsyncSession,
    *,
    issuer_id: uuid.UUID | None = None,
    instrument_id: uuid.UUID | None = None,
    alias: str,
    kind: str,
    valid_from: date,
    valid_to: date | None = None,
    ambiguous: bool = False,
    basis: str,
    now: datetime,
) -> EntityAlias:
    """Register a name for a company or instrument, from the day it began to apply."""

    _aware(now)
    if (issuer_id is None) == (instrument_id is None):
        raise AliasError("name exactly one of an issuer and an instrument")
    if kind not in ALIAS_KINDS:
        raise AliasError(f"kind must be one of {', '.join(ALIAS_KINDS)}")
    name = " ".join(alias.split())
    normalized = normalize(name)
    if len(normalized) < MIN_ALIAS_LENGTH:
        raise AliasError(f"a name needs at least {MIN_ALIAS_LENGTH} letters or digits")
    if len(name) > MAX_NAME:
        raise AliasError(f"the name is {len(name)} characters; the limit is {MAX_NAME}")
    if valid_to is not None and valid_to < valid_from:
        raise AliasError("the last day it applied is before the first")
    if looks_like_a_ticker(name) and not ambiguous:
        raise AliasError(
            f"{name!r} is the shape of a ticker, and a bare ticker is never a company. Register it "
            "as ambiguous (it then links only when the text also names the company some other "
            "way), or give the symbol with its market in the instrument records."
        )
    reason = _basis(basis)
    if issuer_id is not None:
        if await session.get(Issuer, issuer_id) is None:
            raise AliasError(f"no issuer {issuer_id}")
        entity_type, entity = "ISSUER", issuer_id
    else:
        if instrument_id is None or await session.get(Instrument, instrument_id) is None:
            raise AliasError(f"no instrument {instrument_id}")
        entity_type, entity = "INSTRUMENT", instrument_id
    clash = (
        await session.execute(
            select(EntityAlias.alias_id).where(
                EntityAlias.normalized_alias == normalized,
                EntityAlias.entity_type == entity_type,
                EntityAlias.valid_from == valid_from,
                (EntityAlias.issuer_id == entity)
                if issuer_id is not None
                else (EntityAlias.instrument_id == entity),
            )
        )
    ).scalar_one_or_none()
    if clash is not None:
        raise AliasError("that name is already registered for it from that day")
    row = EntityAlias(
        alias_id=uuid.uuid4(),
        entity_type=entity_type,
        issuer_id=issuer_id,
        instrument_id=instrument_id,
        alias=name,
        normalized_alias=normalized,
        kind=kind,
        ambiguous=ambiguous,
        valid_from=valid_from,
        valid_to=valid_to,
        basis=reason,
        created_at=now,
    )
    session.add(row)
    AuditRepository(session).add(
        build_audit_event(
            AuditEventName.NEWS_ALIAS_ADDED,
            occurred_at=now,
            outcome="success",
            severity="info",
            actor_type="cli",
            resource_type="entity_alias",
            resource_id=str(row.alias_id),
            metadata={
                "entity_type": entity_type,
                "entity_id": str(entity),
                "alias": name,
                "kind": kind,
                "ambiguous": ambiguous,
                "valid_from": valid_from.isoformat(),
                "basis": reason,
            },
        )
    )
    await session.flush()
    return row


async def retire_alias(
    session: AsyncSession, alias_id: uuid.UUID, *, last_day: date, note: str, now: datetime
) -> EntityAlias:
    """End a name: ``last_day`` is the last day it applied. Events from later days no longer match
    it; links it already made stay, and a person retracts any that were wrong."""

    _aware(now)
    reason = _basis(note)
    row = (
        await session.execute(
            select(EntityAlias).where(EntityAlias.alias_id == alias_id).with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise AliasError(f"no alias {alias_id}")
    if row.valid_to is not None:
        raise AliasError(f"it already ended on {row.valid_to.isoformat()}")
    if last_day < row.valid_from:
        raise AliasError(f"it began on {row.valid_from.isoformat()}; it cannot end before that")
    row.valid_to = last_day
    AuditRepository(session).add(
        build_audit_event(
            AuditEventName.NEWS_ALIAS_RETIRED,
            occurred_at=now,
            outcome="success",
            severity="info",
            actor_type="cli",
            resource_type="entity_alias",
            resource_id=str(row.alias_id),
            metadata={
                "entity_type": row.entity_type,
                "entity_id": str(row.issuer_id or row.instrument_id),
                "alias": row.alias,
                "last_day": last_day.isoformat(),
                "note": reason,
            },
        )
    )
    await session.flush()
    return row


async def list_aliases(
    session: AsyncSession,
    *,
    issuer_id: uuid.UUID | None = None,
    instrument_id: uuid.UUID | None = None,
    active_on: date | None = None,
) -> list[EntityAlias]:
    """Every name, ended ones included unless a day is given, ordered by name then first day."""

    statement = select(EntityAlias)
    if issuer_id is not None:
        statement = statement.where(EntityAlias.issuer_id == issuer_id)
    if instrument_id is not None:
        statement = statement.where(EntityAlias.instrument_id == instrument_id)
    if active_on is not None:
        statement = statement.where(
            EntityAlias.valid_from <= active_on,
            (EntityAlias.valid_to.is_(None)) | (EntityAlias.valid_to >= active_on),
        )
    rows = await session.execute(
        statement.order_by(
            EntityAlias.normalized_alias, EntityAlias.valid_from, EntityAlias.alias_id
        )
    )
    return list(rows.scalars().all())
