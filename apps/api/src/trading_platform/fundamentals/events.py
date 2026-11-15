"""SEC filing events (M8.32, M8.52, M8.53): every filing is also an entry on the company timeline.

The event is a view of the filing row, so it is rebuilt from it and never edited by hand:

* ``occurred_at`` is the regulator's acceptance time (the announcement), absent when the source gave
  none; it is never replaced by the filing date, which is a date and not a moment
* ``observed_at`` is when WE first saw the filing and never changes
* ``effective_date`` is the report period end, what the filing is ABOUT
* everything else that is a different kind of date (filed date, period start) or an event-specific
  fact (the 8-K item numbers, the form) lives in ``payload``, so no two meanings share a column

Syncing is idempotent on ``(source, source_event_id)`` (the accession). A corrected filing updates
the descriptive fields; ``observed_at`` and ``created_at`` are written once.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.fundamentals.domain.filings import (
    V1_FORMS,
    is_amendment_form,
    sec_archive_dir,
)
from trading_platform.fundamentals.models import CompanyEventRow, RegulatoryFiling
from trading_platform.instruments.enums import IssuerIdentifierType, RelationshipType
from trading_platform.instruments.models import IssuerIdentifier, IssuerInstrumentLink

EVENT_PARSER_VERSION = "sec-events-1"
EVENT_TYPE_FILING = "REGULATORY_FILING"
SEC = "SEC"
_EVENT_NAMESPACE = uuid.UUID("5b7e1c42-8a39-4d0f-9c64-3f2a1d8e7b90")

# the columns a corrected filing may change; the rest of the row is written once
_MUTABLE = (
    "instrument_id",
    "event_type",
    "occurred_at",
    "effective_date",
    "title",
    "summary",
    "source_url",
    "raw_artifact_id",
    "payload",
    "parser_version",
)


@dataclass(frozen=True)
class EventSyncResult:
    created: int
    updated: int
    unchanged: int


def event_id_for(source: str, source_event_id: str) -> uuid.UUID:
    """Stable, so the same filing is the same event on every machine and every run."""

    return uuid.uuid5(_EVENT_NAMESPACE, f"{source}|{source_event_id}")


def build_filing_event(
    filing: RegulatoryFiling, *, cik: str, instrument_id: uuid.UUID | None
) -> dict[str, Any]:
    """The column values of the event for one filing."""

    items = (filing.items or "").strip() or None
    url = filing.primary_document_url or sec_archive_dir(cik, filing.source_filing_id)
    return {
        "event_id": event_id_for(SEC, filing.source_filing_id),
        "instrument_id": instrument_id,
        "issuer_id": filing.issuer_id,
        "source": SEC,
        "source_event_id": filing.source_filing_id,
        "event_type": EVENT_TYPE_FILING,
        "occurred_at": filing.accepted_at,
        "observed_at": filing.first_observed_at,
        "effective_date": filing.report_period_end,
        "title": f"{filing.form_type} filed",
        "summary": f"Items: {items}" if items else None,
        "source_url": url,
        "raw_artifact_id": filing.raw_artifact_id,
        "payload": {
            "form": filing.form_type,
            "accession": filing.source_filing_id,
            "is_amendment": is_amendment_form(filing.form_type),
            "in_v1_scope": filing.form_type in V1_FORMS,
            "filed_date": filing.filed_date.isoformat(),
            "report_period_start": None
            if filing.report_period_start is None
            else filing.report_period_start.isoformat(),
            "items": items,
            "primary_document": filing.primary_document,
        },
        "parser_version": EVENT_PARSER_VERSION,
    }


async def _unambiguous_instrument(session: AsyncSession, issuer_id: uuid.UUID) -> uuid.UUID | None:
    """The one instrument this issuer currently issues, or None. With two or more there is no
    honest choice to make here, so the event attaches to the issuer only."""

    linked = (
        (
            await session.execute(
                select(IssuerInstrumentLink.instrument_id).where(
                    IssuerInstrumentLink.issuer_id == issuer_id,
                    IssuerInstrumentLink.relationship_type == RelationshipType.ISSUER.value,
                    IssuerInstrumentLink.valid_to.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    unique = set(linked)
    return unique.pop() if len(unique) == 1 else None


async def sync_filing_events(session: AsyncSession, issuer_id: uuid.UUID) -> EventSyncResult:
    """Create or refresh the event of every SEC filing the issuer has."""

    cik = (
        await session.execute(
            select(IssuerIdentifier.id_value).where(
                IssuerIdentifier.issuer_id == issuer_id,
                IssuerIdentifier.id_type == IssuerIdentifierType.SEC_CIK.value,
            )
        )
    ).scalar_one_or_none()
    if cik is None:
        return EventSyncResult(0, 0, 0)  # not an SEC issuer: these events are SEC filings
    instrument_id = await _unambiguous_instrument(session, issuer_id)
    filings = (
        (
            await session.execute(
                select(RegulatoryFiling).where(
                    RegulatoryFiling.issuer_id == issuer_id, RegulatoryFiling.source == SEC
                )
            )
        )
        .scalars()
        .all()
    )
    existing = {
        row.source_event_id: row
        for row in (
            await session.execute(
                select(CompanyEventRow).where(
                    CompanyEventRow.issuer_id == issuer_id, CompanyEventRow.source == SEC
                )
            )
        )
        .scalars()
        .all()
    }
    created = updated = unchanged = 0
    for filing in filings:
        values = build_filing_event(filing, cik=cik, instrument_id=instrument_id)
        row = existing.get(filing.source_filing_id)
        if row is None:
            session.add(CompanyEventRow(**values))
            created += 1
            continue
        changed = [name for name in _MUTABLE if getattr(row, name) != values[name]]
        for name in changed:
            setattr(row, name, values[name])
        updated += bool(changed)
        unchanged += not changed
    await session.flush()
    return EventSyncResult(created, updated, unchanged)
