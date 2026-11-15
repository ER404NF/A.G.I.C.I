"""Reconciliation-candidate review (M3.5.11, M3.8.2, M3.18).

``approve`` of a ``POSSIBLE_SYMBOL_CHANGE`` is the ONLY path by which two instrument
UUIDs are combined, and it is a person's decision, never automatic ("name similarity
alone is never sufficient", M3.8.2). Semantics:

* the OLD instrument (the candidate's ``old_instrument_id``) is the survivor and keeps its
  UUID — so every watchlist, alert and backtest referencing it needs no migration;
* its current listing alias is closed (kept as a ``FORMER_SYMBOL`` so the old ticker still
  resolves historically) and the new symbol becomes its primary listing alias;
* the instrument that reconciliation created for the new symbol is retired: its watchlist
  items move to the survivor (skipping duplicates), its aliases move over, it becomes
  ``INACTIVE`` and an ``instrument_redirects`` row points it at the survivor, so the retired
  UUID stays resolvable.

Alias validity uses the approval DATE as an *observed* boundary; the status event carries
``effective_at = NULL`` because the true effective date is not known (never fabricated).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.audit.repository import AuditRepository
from trading_platform.audit.service import AuditEventName, build_audit_event
from trading_platform.instruments.enums import (
    AliasType,
    CandidateStatus,
    CandidateType,
    InstrumentType,
    LifecycleStatus,
    StatusEventType,
)
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentReconciliationCandidate,
    InstrumentRedirect,
    InstrumentSourceRecord,
    InstrumentStatusEvent,
    Venue,
)
from trading_platform.instruments.normalization import USListedSymbolNormalizer
from trading_platform.watchlists.models import WatchlistItem

_SYMBOLS = USListedSymbolNormalizer()


class CandidateError(Exception):
    """Candidate missing, already reviewed, or not applicable."""


async def list_candidates(
    session: AsyncSession, status: CandidateStatus | None = CandidateStatus.PENDING
) -> list[InstrumentReconciliationCandidate]:
    statement = select(InstrumentReconciliationCandidate).order_by(
        InstrumentReconciliationCandidate.created_at, InstrumentReconciliationCandidate.candidate_id
    )
    if status is not None:
        statement = statement.where(InstrumentReconciliationCandidate.status == status.value)
    return list((await session.execute(statement)).scalars().all())


async def _pending(
    session: AsyncSession, candidate_id: uuid.UUID
) -> InstrumentReconciliationCandidate:
    candidate = await session.get(InstrumentReconciliationCandidate, candidate_id)
    if candidate is None:
        raise CandidateError(f"unknown candidate {candidate_id}")
    if candidate.status != CandidateStatus.PENDING.value:
        raise CandidateError(f"candidate already {candidate.status}")
    return candidate


def _audit(
    session: AsyncSession,
    event: AuditEventName,
    candidate: InstrumentReconciliationCandidate,
    now: datetime,
    extra: dict[str, Any],
) -> None:
    AuditRepository(session).add(
        build_audit_event(
            event,
            occurred_at=now,
            outcome="success",
            severity="info",
            actor_type="cli",  # reviewed from the operator CLI, not over HTTP
            resource_type="reconciliation_candidate",
            resource_id=str(candidate.candidate_id),
            metadata={
                "candidate_type": candidate.candidate_type,
                "old_symbol": candidate.evidence.get("old_symbol"),
                "new_symbol": candidate.evidence.get("new_symbol"),
                **extra,
            },
        )
    )


async def reject(session: AsyncSession, candidate_id: uuid.UUID, *, now: datetime) -> None:
    candidate = await _pending(session, candidate_id)
    candidate.status = CandidateStatus.REJECTED.value
    candidate.reviewed_at = now
    _audit(session, AuditEventName.INSTRUMENT_CANDIDATE_REJECTED, candidate, now, {})
    await session.flush()


async def approve(session: AsyncSession, candidate_id: uuid.UUID, *, now: datetime) -> uuid.UUID:
    """Apply an approved candidate; returns the surviving instrument id. The caller commits
    and should rebuild the search projection afterwards."""

    candidate = await _pending(session, candidate_id)
    if candidate.candidate_type != CandidateType.POSSIBLE_SYMBOL_CHANGE.value:
        raise CandidateError(
            f"{candidate.candidate_type} has no automatic apply; resolve it manually"
        )
    if candidate.old_instrument_id is None or candidate.new_source_record_id is None:
        raise CandidateError("candidate is missing its instrument or source record")

    survivor = await session.get(Instrument, candidate.old_instrument_id)
    record = await session.get(InstrumentSourceRecord, candidate.new_source_record_id)
    if survivor is None or record is None:
        raise CandidateError("candidate references a missing instrument or source record")

    new_symbol = record.parsed_symbol or record.source_key
    key = _SYMBOLS.normalize_for_match(new_symbol)
    loser = await _find_new_instrument(session, key, record.parsed_exchange, survivor.instrument_id)
    if loser is None:
        raise CandidateError(
            f"no instrument for {new_symbol!r} exists yet; reconcile the snapshot first"
        )

    today = now.date()
    await _swap_symbol(session, survivor, loser, new_symbol, today)
    await _retire_loser(session, survivor, loser, now)

    session.add(
        InstrumentStatusEvent(
            instrument_id=survivor.instrument_id,
            event_type=StatusEventType.SYMBOL_CHANGED.value,
            effective_at=None,  # never fabricated; the alias boundary is only the approval date
            observed_at=now,
            source_id="manual_reconciliation",
            details={
                "candidate_id": str(candidate.candidate_id),
                "old_symbol": candidate.evidence.get("old_symbol"),
                "new_symbol": new_symbol,
                "retired_instrument_id": str(loser.instrument_id),
            },
        )
    )
    candidate.status = CandidateStatus.ACCEPTED.value
    candidate.reviewed_at = now
    _audit(
        session,
        AuditEventName.INSTRUMENT_CANDIDATE_APPROVED,
        candidate,
        now,
        {"survivor_instrument_id": str(survivor.instrument_id)},
    )
    await session.flush()
    return survivor.instrument_id


async def _find_new_instrument(
    session: AsyncSession, key: str, mic: str | None, survivor_id: uuid.UUID
) -> Instrument | None:
    statement = (
        select(Instrument, InstrumentAlias.alias_value)
        .join(InstrumentAlias, InstrumentAlias.instrument_id == Instrument.instrument_id)
        .outerjoin(Venue, Venue.venue_id == InstrumentAlias.venue_id)
        .where(
            InstrumentAlias.alias_type == AliasType.LISTING_SYMBOL.value,
            InstrumentAlias.valid_to.is_(None),
            Instrument.instrument_id != survivor_id,
            Instrument.lifecycle_status == LifecycleStatus.ACTIVE.value,
        )
    )
    if mic:
        statement = statement.where(Venue.mic == mic)
    matches = [
        instrument
        for instrument, value in (await session.execute(statement)).all()
        if _SYMBOLS.normalize_for_match(value) == key
    ]
    return matches[0] if len(matches) == 1 else None


async def _swap_symbol(
    session: AsyncSession,
    survivor: Instrument,
    loser: Instrument,
    new_symbol: str,
    today: date,
) -> None:
    current = (
        (
            await session.execute(
                select(InstrumentAlias).where(
                    InstrumentAlias.instrument_id == survivor.instrument_id,
                    InstrumentAlias.alias_type == AliasType.LISTING_SYMBOL.value,
                    InstrumentAlias.valid_to.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    venue_id = survivor.primary_venue_id
    source_id = "manual_reconciliation"
    for alias in current:
        alias.alias_type = AliasType.FORMER_SYMBOL.value
        alias.valid_to = today
        alias.is_primary = False
        venue_id = alias.venue_id or venue_id
        source_id = alias.source_id

    loser_aliases = (
        (
            await session.execute(
                select(InstrumentAlias).where(InstrumentAlias.instrument_id == loser.instrument_id)
            )
        )
        .scalars()
        .all()
    )
    for alias in loser_aliases:
        # the new listing alias (and any CQS/Nasdaq variants) now belong to the survivor
        alias.instrument_id = survivor.instrument_id
        if alias.alias_type == AliasType.LISTING_SYMBOL.value:
            alias.valid_from = today
            alias.is_primary = True
            source_id = alias.source_id
            venue_id = alias.venue_id or venue_id
    if not any(a.alias_type == AliasType.LISTING_SYMBOL.value for a in loser_aliases):
        session.add(
            InstrumentAlias(
                instrument_id=survivor.instrument_id,
                alias_type=AliasType.LISTING_SYMBOL.value,
                alias_value=new_symbol,
                normalized_alias=_SYMBOLS.normalize_for_match(new_symbol),
                venue_id=venue_id,
                source_id=source_id,
                valid_from=today,
                is_primary=True,
            )
        )

    survivor.display_symbol = new_symbol
    survivor.display_name = loser.display_name
    if survivor.instrument_type == InstrumentType.UNKNOWN.value:
        survivor.instrument_type = loser.instrument_type
    survivor.lifecycle_status = LifecycleStatus.ACTIVE.value


async def _retire_loser(
    session: AsyncSession, survivor: Instrument, loser: Instrument, now: datetime
) -> None:
    survivor_lists = set(
        (
            await session.execute(
                select(WatchlistItem.watchlist_id).where(
                    WatchlistItem.instrument_id == survivor.instrument_id
                )
            )
        ).scalars()
    )
    items = (
        (
            await session.execute(
                select(WatchlistItem).where(WatchlistItem.instrument_id == loser.instrument_id)
            )
        )
        .scalars()
        .all()
    )
    for item in items:
        if item.watchlist_id in survivor_lists:
            await session.delete(item)  # the survivor is already in that list
        else:
            item.instrument_id = survivor.instrument_id
    await session.execute(
        update(InstrumentReconciliationCandidate)
        .where(InstrumentReconciliationCandidate.old_instrument_id == loser.instrument_id)
        .values(old_instrument_id=survivor.instrument_id)
    )
    loser.lifecycle_status = LifecycleStatus.INACTIVE.value
    loser.inactive_from = now.date()
    await session.execute(
        delete(InstrumentRedirect).where(
            InstrumentRedirect.old_instrument_id == loser.instrument_id
        )
    )
    session.add(
        InstrumentRedirect(
            old_instrument_id=loser.instrument_id,
            new_instrument_id=survivor.instrument_id,
            reason="approved POSSIBLE_SYMBOL_CHANGE",
        )
    )
