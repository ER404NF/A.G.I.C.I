"""Point-in-time knowledge (M8.29-M8.31).

Every fact version carries ``knowledge_start``: the moment it could first be known. A later filing
that reports a DIFFERENT value for the same metric and period supersedes the earlier version from
ITS knowledge_start, never before, so a restatement cannot leak backwards into a backtest. A later
filing that repeats the same value (the ordinary comparative column) confirms the version and does
not start a new one. Superseded versions are never deleted.

``knowledge_start`` is ``max(accepted_at, first_observed_at)`` (M8.31, conservative): the
regulator's timestamp is not proof the market could trade on it, and our own first observation is a
floor we can actually prove. When the regulator gave no acceptance time, only our own observation
is used, never the filing date (a date is not a time of day).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum


class QueryMode(StrEnum):
    AS_FILED_AT = "AS_FILED_AT"  # what was knowable at a given instant
    LATEST_KNOWN = "LATEST_KNOWN"  # the most recent value we hold
    ORIGINAL_ONLY = "ORIGINAL_ONLY"  # the first value ever published


def knowledge_start(accepted_at: datetime | None, first_observed_at: datetime) -> datetime:
    for moment in (accepted_at, first_observed_at):
        if moment is not None and moment.tzinfo is None:
            raise ValueError("knowledge timestamps must be timezone-aware")
    if accepted_at is None:
        return first_observed_at
    return max(accepted_at, first_observed_at)


@dataclass(frozen=True)
class FactKey:
    issuer_id: str
    metric: str
    period_start: date | None
    period_end: date | None
    instant: date | None
    unit: str


@dataclass(frozen=True)
class KnownFact:
    key: FactKey
    value: Decimal
    accession: str
    source_fact_id: str
    knowledge_start: datetime


@dataclass(frozen=True)
class FactVersion:
    key: FactKey
    value: Decimal
    accession: str  # the filing that first published this value
    source_fact_id: str
    knowledge_start: datetime
    knowledge_end: datetime | None  # None = still current
    confirmed_by: tuple[str, ...]  # later filings that repeated the same value


def build_versions(facts: list[KnownFact]) -> list[FactVersion]:
    """The version history of ONE key, oldest first. Ties in knowledge_start break on accession so
    the outcome never depends on input order."""

    if not facts:
        return []
    if len({f.key for f in facts}) != 1:
        raise ValueError("versions are built one fact key at a time")
    ordered = sorted(facts, key=lambda f: (f.knowledge_start, f.accession, f.source_fact_id))
    versions: list[FactVersion] = []
    for fact in ordered:
        if versions and versions[-1].value == fact.value:
            last = versions[-1]
            if fact.accession != last.accession and fact.accession not in last.confirmed_by:
                versions[-1] = replace(last, confirmed_by=(*last.confirmed_by, fact.accession))
            continue
        if versions:
            versions[-1] = replace(versions[-1], knowledge_end=fact.knowledge_start)
        versions.append(
            FactVersion(
                key=fact.key,
                value=fact.value,
                accession=fact.accession,
                source_fact_id=fact.source_fact_id,
                knowledge_start=fact.knowledge_start,
                knowledge_end=None,
                confirmed_by=(),
            )
        )
    return versions


def select_version(
    versions: list[FactVersion], mode: QueryMode, as_of: datetime | None = None
) -> FactVersion | None:
    if not versions:
        return None
    if mode is QueryMode.ORIGINAL_ONLY:
        return versions[0]
    if mode is QueryMode.LATEST_KNOWN:
        return versions[-1]
    if as_of is None or as_of.tzinfo is None:
        raise ValueError("AS_FILED_AT needs a timezone-aware instant")
    for version in reversed(versions):
        if version.knowledge_start <= as_of:
            return version
    return None  # nothing was known yet: an absent value, never a later one
