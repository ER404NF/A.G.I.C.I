"""SEC issuer / CIK enrichment (M3.8.1).

Takes a STAGED ``sec_company_tickers_exchange`` snapshot and attaches issuers to instruments the
Nasdaq directories already created. Conservative, like the rest of reconciliation:

* the CIK identifies the ISSUER, never a security: it becomes an ``issuers`` row with an
  ``SEC_CIK`` identifier and an ``issuer_instrument_links`` row per matched instrument, so
  BRK-A and BRK-B share one issuer and stay two instruments;
* matching is by U.S.-normalized ticker plus exchange context. ONE strong match attaches; no
  match keeps the listing as it is (an instrument without a CIK is valid); several matches are
  reported ``ambiguous`` and never guessed;
* an instrument already linked to a DIFFERENT CIK is a conflict: reported, never relinked;
* re-running is idempotent (issuers are found by CIK, existing links are skipped).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.instruments.enums import (
    AliasType,
    IngestStatus,
    IssuerIdentifierType,
    LifecycleStatus,
    RelationshipType,
)
from trading_platform.instruments.models import (
    Instrument,
    InstrumentAlias,
    InstrumentSourceRecord,
    Issuer,
    IssuerIdentifier,
    IssuerInstrumentLink,
    SourceSnapshot,
    Venue,
)
from trading_platform.instruments.normalization import (
    GenericNameNormalizer,
    USListedSymbolNormalizer,
)
from trading_platform.instruments.reconcile_service import SnapshotNotReconcilableError

SEC_SOURCE_ID = "sec_company_tickers_exchange"

# Project mapping of the SEC file's ``exchange`` strings to MICs (verify before extending).
# An unmapped/absent exchange means "no venue context": the ticker must then match exactly one
# active instrument anywhere.
DEFAULT_SEC_EXCHANGE_TO_MIC: Mapping[str, str] = {
    "Nasdaq": "XNAS",
    "NYSE": "XNYS",
    "NYSE American": "XASE",
    "NYSE Arca": "ARCX",
    "CBOE": "BATS",
    "Cboe": "BATS",
}

WARNING_AMBIGUOUS = "SEC_TICKER_AMBIGUOUS"
WARNING_CIK_CONFLICT = "SEC_CIK_CONFLICT"

_SYMBOLS = USListedSymbolNormalizer()
_NAMES = GenericNameNormalizer()


@dataclass(frozen=True)
class SecRow:
    source_record_id: str
    cik: str
    name: str
    ticker: str
    exchange: str | None


@dataclass(frozen=True)
class InstrumentRef:
    instrument_id: str
    symbol: str
    mic: str | None
    linked_cik: str | None = None  # the SEC CIK this instrument is already linked to, if any


@dataclass(frozen=True)
class EnrichmentWarning:
    code: str
    message: str
    source_record_id: str | None = None


@dataclass
class EnrichmentPlan:
    new_issuers: dict[str, str] = field(default_factory=dict)  # cik -> legal name
    renamed_issuers: dict[str, str] = field(default_factory=dict)  # cik -> new legal name
    links: list[tuple[str, str]] = field(default_factory=list)  # (cik, instrument_id)
    already_linked: int = 0
    unmatched: int = 0
    warnings: list[EnrichmentWarning] = field(default_factory=list)

    def summary(self) -> dict[str, int]:
        return {
            "new_issuers": len(self.new_issuers),
            "renamed_issuers": len(self.renamed_issuers),
            "links": len(self.links),
            "already_linked": self.already_linked,
            "unmatched": self.unmatched,
            "ambiguous": sum(1 for w in self.warnings if w.code == WARNING_AMBIGUOUS),
            "conflicts": sum(1 for w in self.warnings if w.code == WARNING_CIK_CONFLICT),
        }


def plan_sec_enrichment(
    rows: Sequence[SecRow],
    instruments: Sequence[InstrumentRef],
    known_issuers: Mapping[str, str],
    exchange_to_mic: Mapping[str, str] = DEFAULT_SEC_EXCHANGE_TO_MIC,
) -> EnrichmentPlan:
    """``known_issuers`` maps an existing CIK -> its current legal name."""

    plan = EnrichmentPlan()
    by_symbol: dict[str, list[InstrumentRef]] = defaultdict(list)
    for ref in instruments:
        by_symbol[_SYMBOLS.normalize_for_match(ref.symbol)].append(ref)

    planned_links: set[tuple[str, str]] = set()
    for row in rows:
        candidates = by_symbol.get(_SYMBOLS.normalize_for_match(row.ticker), [])
        mic = exchange_to_mic.get(row.exchange or "")
        if mic is not None:
            candidates = [c for c in candidates if c.mic == mic]
        if not candidates:
            plan.unmatched += 1  # a valid market instrument without a CIK stays as it is
            continue
        if len(candidates) > 1:
            plan.warnings.append(
                EnrichmentWarning(
                    WARNING_AMBIGUOUS,
                    f"{row.ticker} ({row.exchange}) matches {len(candidates)} instruments; "
                    "not attached",
                    row.source_record_id,
                )
            )
            continue

        target = candidates[0]
        if target.linked_cik is not None and target.linked_cik != row.cik:
            plan.warnings.append(
                EnrichmentWarning(
                    WARNING_CIK_CONFLICT,
                    f"{row.ticker} is already linked to CIK {target.linked_cik}; "
                    f"the SEC file says {row.cik}; not relinked",
                    row.source_record_id,
                )
            )
            continue

        if row.cik not in known_issuers and row.cik not in plan.new_issuers:
            plan.new_issuers[row.cik] = row.name
        elif row.cik in known_issuers and _NAMES.normalize_for_match(
            known_issuers[row.cik]
        ) != _NAMES.normalize_for_match(row.name):
            plan.renamed_issuers[row.cik] = row.name

        if target.linked_cik == row.cik:
            plan.already_linked += 1
        elif (row.cik, target.instrument_id) not in planned_links:
            planned_links.add((row.cik, target.instrument_id))
            plan.links.append((row.cik, target.instrument_id))
    return plan


# -- database side ---------------------------------------------------------------------------
async def _load_rows(session: AsyncSession, snapshot_id: uuid.UUID) -> list[SecRow]:
    snapshot = await session.get(SourceSnapshot, snapshot_id)
    if snapshot is None:
        raise SnapshotNotReconcilableError(f"unknown snapshot {snapshot_id}")
    if snapshot.source_id != SEC_SOURCE_ID:
        raise SnapshotNotReconcilableError("not a SEC snapshot")
    if snapshot.ingest_status != IngestStatus.STAGED.value:
        raise SnapshotNotReconcilableError(
            f"snapshot is {snapshot.ingest_status}; only STAGED snapshots can be reconciled"
        )
    records = (
        (
            await session.execute(
                select(InstrumentSourceRecord)
                .where(InstrumentSourceRecord.snapshot_id == snapshot_id)
                .order_by(InstrumentSourceRecord.source_key)
            )
        )
        .scalars()
        .all()
    )
    return [
        SecRow(
            source_record_id=str(record.source_record_id),
            cik=str(record.raw_record["cik"]),
            name=str(record.raw_record["name"]),
            ticker=str(record.raw_record["ticker"]),
            exchange=record.raw_record.get("exchange"),
        )
        for record in records
    ]


async def _load_state(
    session: AsyncSession,
) -> tuple[list[InstrumentRef], dict[str, str], dict[str, uuid.UUID]]:
    linked: dict[uuid.UUID, str] = {}
    for instrument_id, cik in (
        await session.execute(
            select(IssuerInstrumentLink.instrument_id, IssuerIdentifier.id_value)
            .join(IssuerIdentifier, IssuerIdentifier.issuer_id == IssuerInstrumentLink.issuer_id)
            .where(IssuerIdentifier.id_type == IssuerIdentifierType.SEC_CIK.value)
        )
    ).all():
        linked[instrument_id] = cik

    refs = [
        InstrumentRef(
            str(inst.instrument_id), alias.alias_value, venue.mic, linked.get(inst.instrument_id)
        )
        for alias, inst, venue in (
            await session.execute(
                select(InstrumentAlias, Instrument, Venue)
                .join(Instrument, Instrument.instrument_id == InstrumentAlias.instrument_id)
                # a currency pair has a listing symbol but no venue; the SEC lists companies only
                .join(Venue, Venue.venue_id == InstrumentAlias.venue_id)
                .where(
                    InstrumentAlias.alias_type == AliasType.LISTING_SYMBOL.value,
                    InstrumentAlias.valid_to.is_(None),
                    Instrument.lifecycle_status == LifecycleStatus.ACTIVE.value,
                )
            )
        ).all()
    ]
    issuer_names: dict[str, str] = {}
    issuer_ids: dict[str, uuid.UUID] = {}
    for issuer, cik in (
        await session.execute(
            select(Issuer, IssuerIdentifier.id_value)
            .join(IssuerIdentifier, IssuerIdentifier.issuer_id == Issuer.issuer_id)
            .where(IssuerIdentifier.id_type == IssuerIdentifierType.SEC_CIK.value)
        )
    ).all():
        issuer_names[cik] = issuer.legal_name
        issuer_ids[cik] = issuer.issuer_id
    return refs, issuer_names, issuer_ids


async def build_sec_plan(
    factory: async_sessionmaker[AsyncSession], snapshot_id: uuid.UUID
) -> EnrichmentPlan:
    """Dry run: read-only."""

    async with factory() as session:
        rows = await _load_rows(session, snapshot_id)
        refs, names, _ = await _load_state(session)
        return plan_sec_enrichment(rows, refs, names)


async def apply_sec_plan(
    factory: async_sessionmaker[AsyncSession],
    plan: EnrichmentPlan,
    snapshot_id: uuid.UUID,
) -> dict[str, int]:
    """Write the plan atomically and mark the snapshot RECONCILED."""

    async with factory() as session:
        await _load_rows(session, snapshot_id)  # re-validates STAGED inside this transaction
        _, _, issuer_ids = await _load_state(session)

        for cik, name in plan.new_issuers.items():
            issuer = Issuer(legal_name=name, normalized_name=_NAMES.normalize_for_match(name))
            session.add(issuer)
            await session.flush()
            session.add(
                IssuerIdentifier(
                    issuer_id=issuer.issuer_id,
                    id_type=IssuerIdentifierType.SEC_CIK.value,
                    id_value=cik,
                    source_id=SEC_SOURCE_ID,
                )
            )
            issuer_ids[cik] = issuer.issuer_id
        for cik, name in plan.renamed_issuers.items():
            issuer_row = await session.get(Issuer, issuer_ids[cik])
            if issuer_row is not None:
                issuer_row.legal_name = name
                issuer_row.normalized_name = _NAMES.normalize_for_match(name)
        for cik, instrument_id in plan.links:
            session.add(
                IssuerInstrumentLink(
                    issuer_id=issuer_ids[cik],
                    instrument_id=uuid.UUID(instrument_id),
                    relationship_type=RelationshipType.ISSUER.value,
                )
            )

        snapshot = await session.get(SourceSnapshot, snapshot_id)
        if snapshot is not None:
            snapshot.ingest_status = IngestStatus.RECONCILED.value
        await session.commit()
        return plan.summary()
