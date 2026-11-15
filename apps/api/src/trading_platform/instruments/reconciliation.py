"""U.S. listing reconciliation: plan first, apply later (M3.8.1, M3.8.2, M3.19).

``plan_us_listings`` is a pure function from staged records + the current
canonical state to a ``ReconciliationPlan``. It touches no database, so it can be
dry-run, reported and reviewed before anything is written ("apply only after the
snapshot is valid", M3.7.1).

Conservative on purpose:

* identity is ``(venue MIC, normalized symbol)`` against ACTIVE listing aliases;
* a new symbol on a venue is a NEW instrument, never a merge. If an existing
  instrument on that venue has the same normalized NAME but a symbol that is no
  longer in the snapshot, a ``POSSIBLE_SYMBOL_CHANGE`` candidate is recorded for a
  person to approve — "name similarity alone is never sufficient for an
  automatic canonical merge" (M3.5.11, M3.8.2);
* rows whose exchange code could not be mapped to a MIC are skipped with a
  warning rather than attached to a guessed venue;
* no ``effective_at`` is ever invented from a current-state snapshot;
* SOURCE DISAPPEARANCE (M3.7.4): an ACTIVE instrument that its own source no longer lists is
  never hard-deleted or delisted. The first missing full snapshot only records a
  ``SOURCE_MISSING_PENDING`` observation; after 2 consecutive missing snapshots it becomes
  INACTIVE (reversible: it is reactivated if it reappears). DELISTED is never automatic.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from trading_platform.instruments.enums import (
    CandidateType,
    InstrumentType,
    LifecycleStatus,
    StatusEventType,
)
from trading_platform.instruments.normalization import (
    GenericNameNormalizer,
    USListedSymbolNormalizer,
)

_SYMBOLS = USListedSymbolNormalizer()
_NAMES = GenericNameNormalizer()

WARNING_UNMAPPED_VENUE = "UNMAPPED_VENUE"
WARNING_UNKNOWN_TYPE = "UNKNOWN_TYPE_KEPT"
WARNING_DUPLICATE_KEY = "DUPLICATE_LISTING_IN_SNAPSHOT"
WARNING_DELISTED_REAPPEARED = "DELISTED_REAPPEARED"
WARNING_TICKER_REUSE = "TICKER_REUSED_BY_DIFFERENT_NAME"

KIND_MISSING_PENDING = "SOURCE_MISSING_PENDING"
KIND_REAPPEARED = "SOURCE_REAPPEARED"
# Consecutive full snapshots an instrument must be missing from before it is deactivated.
DEACTIVATE_AFTER_MISSING = 2


@dataclass(frozen=True)
class StagedListing:
    """A staged directory row, decoupled from the ORM."""

    source_record_id: str
    source_id: str
    symbol: str
    name: str
    instrument_type: InstrumentType
    mic: str | None
    test_issue: bool
    classification_source: str
    classification_confidence: Decimal
    extra_symbols: tuple[tuple[str, str], ...] = ()  # (alias_type, value)
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExistingListing:
    """A canonical instrument as seen through its ACTIVE listing alias."""

    instrument_id: str
    symbol: str
    mic: str
    display_name: str
    instrument_type: InstrumentType
    lifecycle_status: LifecycleStatus
    source_id: str = ""  # the source that created the listing alias
    missing_streak: int = 0  # consecutive missing snapshots recorded so far (0 = none/reset)


@dataclass(frozen=True)
class MarkMissing:
    instrument_id: str
    symbol: str
    mic: str
    consecutive: int
    deactivate: bool


@dataclass(frozen=True)
class CreateInstrument:
    listing: StagedListing
    match_key: str
    # a DELISTED instrument whose symbol this new, unrelated issuer now uses: its listing
    # alias is closed when the new instrument is created
    supersedes_instrument_id: str | None = None


@dataclass(frozen=True)
class UpdateInstrument:
    instrument_id: str
    source_record_id: str
    new_name: str | None = None
    new_type: InstrumentType | None = None
    reactivate: bool = False


@dataclass(frozen=True)
class CreateStatusEvent:
    instrument_id: str | None  # None => the instrument being created (by match_key)
    match_key: str | None
    event_type: StatusEventType
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CreateCandidate:
    old_instrument_id: str
    new_source_record_id: str
    candidate_type: CandidateType
    score: Decimal
    evidence: dict[str, Any]


@dataclass(frozen=True)
class PlanWarning:
    code: str
    message: str
    source_record_id: str | None = None


@dataclass
class ReconciliationPlan:
    creates: list[CreateInstrument] = field(default_factory=list)
    updates: list[UpdateInstrument] = field(default_factory=list)
    status_events: list[CreateStatusEvent] = field(default_factory=list)
    candidates: list[CreateCandidate] = field(default_factory=list)
    warnings: list[PlanWarning] = field(default_factory=list)
    missing: list[MarkMissing] = field(default_factory=list)
    reappeared: list[str] = field(default_factory=list)
    unchanged: int = 0

    def summary(self) -> dict[str, int]:
        return {
            "creates": len(self.creates),
            "updates": len(self.updates),
            "status_events": len(self.status_events),
            "candidates": len(self.candidates),
            "warnings": len(self.warnings),
            "unchanged": self.unchanged,
            "missing": len(self.missing),
            "deactivations": sum(1 for m in self.missing if m.deactivate),
            "reappeared": len(self.reappeared),
        }


def listing_key(mic: str, symbol: str) -> str:
    return f"{mic}:{_SYMBOLS.normalize_for_match(symbol)}"


def plan_us_listings(
    listings: Iterable[StagedListing], existing: Sequence[ExistingListing]
) -> ReconciliationPlan:
    plan = ReconciliationPlan()
    by_key = {listing_key(e.mic, e.symbol): e for e in existing}

    staged: list[tuple[StagedListing, str]] = []
    seen: dict[str, StagedListing] = {}
    for listing in listings:
        if listing.mic is None:
            plan.warnings.append(
                PlanWarning(
                    WARNING_UNMAPPED_VENUE,
                    f"{listing.symbol}: exchange code did not map to a MIC; skipped",
                    listing.source_record_id,
                )
            )
            continue
        key = listing_key(listing.mic, listing.symbol)
        if key in seen:
            plan.warnings.append(
                PlanWarning(
                    WARNING_DUPLICATE_KEY,
                    f"{listing.symbol} appears more than once for {listing.mic}; kept the first",
                    listing.source_record_id,
                )
            )
            continue
        seen[key] = listing
        staged.append((listing, listing.mic))

    present_keys = set(seen)
    # existing instruments per venue whose symbol vanished from this snapshot: the
    # only ones that can be the "old" side of a symbol-change candidate
    vanished_by_name: dict[tuple[str, str], list[ExistingListing]] = {}
    for key, ex in by_key.items():
        if key not in present_keys:
            name_key = (ex.mic, _NAMES.normalize_for_match(ex.display_name))
            vanished_by_name.setdefault(name_key, []).append(ex)

    for listing, mic in staged:
        key = listing_key(mic, listing.symbol)
        current = by_key.get(key)
        if current is None:
            plan.creates.append(CreateInstrument(listing, key))
            plan.status_events.append(
                CreateStatusEvent(None, key, StatusEventType.FIRST_SEEN, {"symbol": listing.symbol})
            )
            name_key = (mic, _NAMES.normalize_for_match(listing.name))
            for old in vanished_by_name.get(name_key, []):
                plan.candidates.append(
                    CreateCandidate(
                        old_instrument_id=old.instrument_id,
                        new_source_record_id=listing.source_record_id,
                        candidate_type=CandidateType.POSSIBLE_SYMBOL_CHANGE,
                        score=Decimal("0.60"),
                        evidence={
                            "old_symbol": old.symbol,
                            "new_symbol": listing.symbol,
                            "venue": mic,
                            "normalized_name": name_key[1],
                            "basis": "same normalized name on the same venue; "
                            "old symbol absent from snapshot",
                            "auto_merge": False,
                        },
                    )
                )
            continue

        if current.lifecycle_status is LifecycleStatus.DELISTED:
            if _NAMES.normalize_for_match(current.display_name) != _NAMES.normalize_for_match(
                listing.name
            ):
                # same symbol, clearly different company: a NEW instrument (ticker reuse,
                # M3.8.2). The old UUID keeps its history; its alias is closed on apply.
                plan.creates.append(CreateInstrument(listing, key, current.instrument_id))
                plan.status_events.append(
                    CreateStatusEvent(
                        None,
                        key,
                        StatusEventType.FIRST_SEEN,
                        {"symbol": listing.symbol, "reused_symbol_of": current.instrument_id},
                    )
                )
                plan.warnings.append(
                    PlanWarning(
                        WARNING_TICKER_REUSE,
                        f"{listing.symbol} on {mic} was a delisted instrument named "
                        f"{current.display_name!r}; created a new instrument for {listing.name!r}",
                        listing.source_record_id,
                    )
                )
                continue
            # same name: possibly a relisting, so it is never silently revived either
            plan.warnings.append(
                PlanWarning(
                    WARNING_DELISTED_REAPPEARED,
                    f"{listing.symbol} on {mic} matches a DELISTED instrument; "
                    "needs review before any change",
                    listing.source_record_id,
                )
            )
            continue

        update = _diff(current, listing)
        if update is None:
            plan.unchanged += 1
            continue
        plan.updates.append(update)
        if update.new_name is not None:
            plan.status_events.append(
                CreateStatusEvent(
                    current.instrument_id,
                    None,
                    StatusEventType.NAME_CHANGED,
                    {"old_name": current.display_name, "new_name": update.new_name},
                )
            )
        if update.reactivate:
            plan.status_events.append(
                CreateStatusEvent(current.instrument_id, None, StatusEventType.ACTIVATED, {})
            )

    covered = {listing.source_id for listing, _ in staged}
    for key, ex in by_key.items():
        if key in present_keys:
            if ex.missing_streak > 0:
                plan.reappeared.append(ex.instrument_id)
            continue
        if ex.source_id in covered and ex.lifecycle_status is LifecycleStatus.ACTIVE:
            streak = ex.missing_streak + 1
            plan.missing.append(
                MarkMissing(
                    ex.instrument_id, ex.symbol, ex.mic, streak, streak >= DEACTIVATE_AFTER_MISSING
                )
            )
    return plan


def _diff(current: ExistingListing, listing: StagedListing) -> UpdateInstrument | None:
    new_name = None
    if _NAMES.normalize_for_match(current.display_name) != _NAMES.normalize_for_match(listing.name):
        new_name = listing.name
    new_type = None
    if listing.instrument_type is not InstrumentType.UNKNOWN and (
        listing.instrument_type is not current.instrument_type
    ):
        new_type = listing.instrument_type
    reactivate = current.lifecycle_status in (LifecycleStatus.INACTIVE, LifecycleStatus.UNKNOWN)
    if new_name is None and new_type is None and not reactivate:
        return None
    return UpdateInstrument(
        instrument_id=current.instrument_id,
        source_record_id=listing.source_record_id,
        new_name=new_name,
        new_type=new_type,
        reactivate=reactivate,
    )
