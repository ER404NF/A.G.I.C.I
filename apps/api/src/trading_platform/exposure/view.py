"""Which facilities an event reached, whose they are, and on what evidence (ADR-0105).

``as_of`` is the moment being looked from. Every part of the answer (the event's details, its
footprint, the facility list) is labelled on its own:

* OBSERVED: the app had saved it by that moment, and had saved it as it was published;
* RECONSTRUCTED: today's copy of an older record. It may differ from what could be seen then.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from trading_platform.core.geometry import Area, IntensityGrid, box_of
from trading_platform.exposure.industries import industry
from trading_platform.exposure.models import (
    EventVersionRow,
    ExposureEventRow,
    ExposureHoldingRow,
    FacilityOwnerRow,
    FacilityRow,
    FacilitySnapshotRow,
    FootprintRow,
    OwnerMatchRow,
)
from trading_platform.exposure.policy import DEFAULT_MIN_INTENSITY, OBSERVED_LAG, assumed_published


class Evidence(StrEnum):
    OBSERVED = "OBSERVED"
    RECONSTRUCTED = "RECONSTRUCTED"


class ViewError(ValueError):
    """The question cannot be answered. The text is for the user."""


@dataclass(frozen=True)
class OwnerShare:
    name: str
    normalized: str
    share: Decimal | None


@dataclass(frozen=True)
class Site:
    facility_id: int
    name: str
    city: str | None
    state: str | None
    latitude: float | None
    longitude: float | None
    naics_code: str | None
    parent_text: str | None
    owner_note: str | None
    owners: tuple[OwnerShare, ...]


@dataclass(frozen=True)
class SiteHit:
    site: Site
    value: float | None  # shaking intensity, or wind in knots; None for an alert area
    holdings: tuple[uuid.UUID, ...]


@dataclass(frozen=True)
class HoldingHit:
    holding: ExposureHoldingRow
    sites: int
    highest: float | None
    #: added to the list, or matched, only after the moment being viewed
    known_later: bool


@dataclass(frozen=True)
class UnmatchedOwner:
    name: str
    normalized: str
    sites: int


@dataclass(frozen=True)
class Chosen[Row]:
    row: Row
    evidence: Evidence


def weakest(*parts: Chosen[Any] | None) -> Evidence:
    """Observed only when every part is: one rebuilt part makes the whole answer rebuilt."""

    observed = all(part is None or part.evidence is Evidence.OBSERVED for part in parts)
    return Evidence.OBSERVED if observed else Evidence.RECONSTRUCTED


@dataclass(frozen=True)
class Coverage:
    sites_in_year: int
    sites_without_location: int
    sites_in_mapped_area: int
    sites_affected: int
    affected_without_owner: int
    holdings: int
    holdings_without_match: int


@dataclass(frozen=True)
class ExposureView:
    event: ExposureEventRow
    version: Chosen[EventVersionRow]
    as_of: datetime | None
    footprint: Chosen[FootprintRow] | None
    footprints: list[tuple[FootprintRow, Evidence | None]]  # None: not available at that moment
    snapshot: Chosen[FacilitySnapshotRow] | None
    years: list[tuple[int, bool]]  # (year, available at that moment)
    minimum: float | None
    hits: list[SiteHit] = field(default_factory=list)
    holdings: list[HoldingHit] = field(default_factory=list)
    unmatched: list[UnmatchedOwner] = field(default_factory=list)
    coverage: Coverage | None = None

    @property
    def evidence(self) -> Evidence:
        return weakest(self.version, self.footprint, self.snapshot)


# -- choosing records for a moment (pure) ----------------------------------------------------------


def record_evidence(
    source_updated_at: datetime, observed_at: datetime, moment: datetime
) -> Evidence | None:
    """None when the record did not exist yet at that moment, here or at its source."""

    if observed_at <= moment:
        prompt = observed_at - source_updated_at <= OBSERVED_LAG
        return Evidence.OBSERVED if prompt else Evidence.RECONSTRUCTED
    return Evidence.RECONSTRUCTED if source_updated_at <= moment else None


def choose_version(
    versions: Sequence[EventVersionRow], moment: datetime
) -> Chosen[EventVersionRow]:
    """What the app had saved comes first, then today's copy of what the source had said.

    An old earthquake is listed today with a later update time. Its place and time are then still
    shown, as reconstructed: without them there is nothing to look at.
    """

    newest = sorted(versions, key=lambda v: (v.source_updated_at, v.observed_at), reverse=True)
    saved = [v for v in newest if v.observed_at <= moment]
    known = saved or [v for v in newest if v.source_updated_at <= moment]
    row = known[0] if known else newest[-1]
    label = record_evidence(row.source_updated_at, row.observed_at, moment)
    return Chosen(row, label or Evidence.RECONSTRUCTED)


def choose_footprint(
    footprints: Sequence[FootprintRow], moment: datetime, wanted: uuid.UUID | None
) -> Chosen[FootprintRow] | None:
    """The newest version of each product, then the product its source prefers."""

    labelled = [
        (row, record_evidence(row.source_updated_at, row.observed_at, moment))
        for row in footprints
        if row.skipped_reason is None
    ]
    if wanted is not None:
        for row, label in labelled:
            if row.footprint_id == wanted:
                if label is None:
                    raise ViewError("That map was not available yet at the moment you are viewing.")
                return Chosen(row, label)
        raise ViewError("That map is not one of this event's maps.")
    saved = [pair for pair in labelled if pair[0].observed_at <= moment]
    known = saved or [pair for pair in labelled if pair[1] is not None]
    newest: dict[str, tuple[FootprintRow, Evidence | None]] = {}
    for pair in sorted(known, key=lambda p: p[0].source_updated_at):
        # an alert's later message replaces the earlier one although it has its own number
        newest[pair[0].product_id if pair[0].kind == "SHAKEMAP" else "one"] = pair
    if not newest:
        return None
    row, label = max(newest.values(), key=lambda p: (p[0].weight, p[0].source_updated_at))
    return Chosen(row, label or Evidence.RECONSTRUCTED)


def snapshot_available(snapshot: FacilitySnapshotRow, moment: datetime) -> bool:
    return snapshot.observed_at <= moment or assumed_published(snapshot.reporting_year) <= moment


def choose_snapshot(
    snapshots: Sequence[FacilitySnapshotRow],
    *,
    started_at: datetime,
    moment: datetime,
    year: int | None,
) -> Chosen[FacilitySnapshotRow] | None:
    """The list for the event's own year, or the newest one before it that was available."""

    known = [s for s in snapshots if snapshot_available(s, moment)]
    if year is not None:
        known = [s for s in known if s.reporting_year == year]
        if not known:
            raise ViewError(f"EPA's {year} list is not saved, or did not exist yet at that moment.")
    if not known:
        return None
    earlier = [s for s in known if s.reporting_year <= started_at.year]
    best = (
        max(s.reporting_year for s in earlier) if earlier else min(s.reporting_year for s in known)
    )
    copies = sorted((s for s in known if s.reporting_year == best), key=lambda s: s.observed_at)
    saved = [s for s in copies if s.observed_at <= moment]
    row = saved[-1] if saved else copies[0]
    observed = row.observed_at <= min(moment, started_at)
    return Chosen(row, Evidence.OBSERVED if observed else Evidence.RECONSTRUCTED)


# -- measuring (cached: a saved snapshot and a saved footprint never change) -----------------------


@dataclass(frozen=True)
class _Reach:
    in_area: int
    values: tuple[tuple[Site, float | None], ...]  # every site inside the footprint


class _Recent[Key, Value]:
    def __init__(self, size: int) -> None:
        self._size = size
        self._items: OrderedDict[Key, Value] = OrderedDict()

    def get(self, key: Key) -> Value | None:
        if key in self._items:
            self._items.move_to_end(key)
        return self._items.get(key)

    def put(self, key: Key, value: Value) -> None:
        self._items[key] = value
        self._items.move_to_end(key)
        while len(self._items) > self._size:
            self._items.popitem(last=False)


_sites: _Recent[uuid.UUID, tuple[Site, ...]] = _Recent(4)
_reach: _Recent[tuple[uuid.UUID, uuid.UUID], _Reach] = _Recent(600)


def shape_of(row: FootprintRow) -> IntensityGrid | list[Area]:
    if row.grid is not None and row.grid_spec is not None:
        return IntensityGrid.unpack(row.grid_spec, row.grid)
    return [Area(a["rings"], a["value"]) for a in row.areas or []]


def measure(shape: IntensityGrid | list[Area], sites: Iterable[Site]) -> _Reach:
    """Shaking at the nearest grid point; for areas, the highest one the site is inside."""

    out: list[tuple[Site, float | None]] = []
    if isinstance(shape, IntensityGrid):
        for site in sites:
            if site.latitude is not None and site.longitude is not None:
                value = shape.at(site.latitude, site.longitude)
                if value is not None:
                    out.append((site, value))
        return _Reach(len(out), tuple(out))
    if not shape:
        return _Reach(0, ())
    box = box_of(shape)
    boxed = [(box_of([area]), area) for area in shape]
    for site in sites:
        if site.latitude is None or site.longitude is None:
            continue
        lat, lon = site.latitude, site.longitude
        if box.contains(lat, lon):
            inside = [a for b, a in boxed if b.contains(lat, lon) and a.contains(lat, lon)]
            if inside:
                out.append((site, max((a.value for a in inside if a.value), default=None)))
    return _Reach(len(out), tuple(out))


async def _load_sites(session: AsyncSession, snapshot_id: uuid.UUID) -> tuple[Site, ...]:
    cached = _sites.get(snapshot_id)
    if cached is not None:
        return cached
    owners: dict[int, list[OwnerShare]] = {}
    for facility_id, name, normalized, share in await session.execute(
        select(
            FacilityOwnerRow.facility_id,
            FacilityOwnerRow.name,
            FacilityOwnerRow.normalized_name,
            FacilityOwnerRow.share,
        )
        .where(FacilityOwnerRow.snapshot_id == snapshot_id)
        .order_by(FacilityOwnerRow.facility_id, FacilityOwnerRow.position)
    ):
        owners.setdefault(facility_id, []).append(OwnerShare(name, normalized, share))
    rows = await session.execute(
        select(
            FacilityRow.facility_id,
            FacilityRow.name,
            FacilityRow.city,
            FacilityRow.state,
            FacilityRow.latitude,
            FacilityRow.longitude,
            FacilityRow.naics_code,
            FacilityRow.parent_text,
            FacilityRow.owner_note,
        )
        .where(FacilityRow.snapshot_id == snapshot_id)
        .order_by(FacilityRow.facility_id)
    )
    sites = tuple(
        Site(**row._mapping, owners=tuple(owners.get(row.facility_id, ()))) for row in rows
    )
    _sites.put(snapshot_id, sites)
    return sites


async def _reached(
    session: AsyncSession, footprint_id: uuid.UUID, snapshot_id: uuid.UUID
) -> _Reach:
    key = (footprint_id, snapshot_id)
    cached = _reach.get(key)
    if cached is not None:
        return cached
    sites = await _load_sites(session, snapshot_id)
    row = await load_shape(session, footprint_id)
    reach = await asyncio.to_thread(lambda: measure(shape_of(row), sites))
    _reach.put(key, reach)
    return reach


async def load_shape(session: AsyncSession, footprint_id: uuid.UUID) -> FootprintRow:
    return (
        await session.execute(
            select(FootprintRow)
            .where(FootprintRow.footprint_id == footprint_id)
            .options(undefer(FootprintRow.grid), undefer(FootprintRow.areas))
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


# -- the user's side -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Portfolio:
    holdings: list[ExposureHoldingRow]
    matches: list[OwnerMatchRow]  # confirmed ones only


async def load_portfolio(
    session: AsyncSession, user_id: uuid.UUID, *, then: datetime | None = None
) -> Portfolio:
    """The list as it is now, or as it was at a moment."""

    held = select(ExposureHoldingRow).where(ExposureHoldingRow.owner_user_id == user_id)
    decided = (
        select(OwnerMatchRow)
        .join(ExposureHoldingRow, ExposureHoldingRow.holding_id == OwnerMatchRow.holding_id)
        .where(ExposureHoldingRow.owner_user_id == user_id, OwnerMatchRow.decision == "MATCH")
    )
    if then is None:
        held = held.where(ExposureHoldingRow.removed_at.is_(None))
        decided = decided.where(
            OwnerMatchRow.undone_at.is_(None), ExposureHoldingRow.removed_at.is_(None)
        )
    else:
        held = held.where(
            ExposureHoldingRow.added_at <= then,
            ExposureHoldingRow.removed_at.is_(None) | (ExposureHoldingRow.removed_at > then),
        )
        decided = decided.where(
            OwnerMatchRow.confirmed_at <= then,
            OwnerMatchRow.undone_at.is_(None) | (OwnerMatchRow.undone_at > then),
        )
    holdings = await session.scalars(held.order_by(ExposureHoldingRow.normalized_name))
    matches = await session.scalars(decided)
    return Portfolio(list(holdings), list(matches))


def _links(portfolio: Portfolio, event: ExposureEventRow) -> dict[str, list[OwnerMatchRow]]:
    """Owner name to matches that apply on the day of the event."""

    day = event.started_at.astimezone(UTC).date()
    held = {h.holding_id for h in portfolio.holdings}
    links: dict[str, list[OwnerMatchRow]] = {}
    for match in portfolio.matches:
        if match.holding_id not in held:
            continue
        if (match.valid_from is None or match.valid_from <= day) and (
            match.valid_to is None or day <= match.valid_to
        ):
            links.setdefault(match.normalized_owner_name, []).append(match)
    return links


def _holdings_of(site: Site, links: dict[str, list[OwnerMatchRow]]) -> tuple[uuid.UUID, ...]:
    found = [m.holding_id for o in site.owners for m in links.get(o.normalized, ())]
    return tuple(dict.fromkeys(found))


def default_minimum(kind: str, minimum: float | None) -> float | None:
    if kind == "EARTHQUAKE":
        return DEFAULT_MIN_INTENSITY if minimum is None else minimum
    return minimum if kind == "STORM" else None


def _enough(value: float | None, minimum: float | None) -> bool:
    return minimum is None or (value is not None and value >= minimum)


# -- the two answers -------------------------------------------------------------------------------


@dataclass(frozen=True)
class EventSummary:
    event: ExposureEventRow
    version: Chosen[EventVersionRow]
    footprint: Chosen[FootprintRow] | None
    evidence: Evidence
    sites: int | None  # None when there is no map or no facility list to count with
    holdings: tuple[uuid.UUID, ...]


async def _snapshots(session: AsyncSession) -> list[FacilitySnapshotRow]:
    return list(await session.scalars(select(FacilitySnapshotRow)))


async def list_events(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    now: datetime,
    as_of: datetime | None = None,
    kind: str | None = None,
    limit: int = 100,
) -> list[EventSummary]:
    moment = as_of or now
    query = select(ExposureEventRow).where(ExposureEventRow.started_at <= moment)
    if kind is not None:
        query = query.where(ExposureEventRow.kind == kind)
    events = list(
        await session.scalars(query.order_by(ExposureEventRow.started_at.desc()).limit(limit))
    )
    ids = [e.event_id for e in events]
    versions: dict[uuid.UUID, list[EventVersionRow]] = {}
    for version in await session.scalars(
        select(EventVersionRow).where(EventVersionRow.event_id.in_(ids))
    ):
        versions.setdefault(version.event_id, []).append(version)
    footprints: dict[uuid.UUID, list[FootprintRow]] = {}
    for row in await session.scalars(select(FootprintRow).where(FootprintRow.event_id.in_(ids))):
        footprints.setdefault(row.event_id, []).append(row)
    snapshots = await _snapshots(session)
    portfolio = await load_portfolio(session, user_id)
    out: list[EventSummary] = []
    for event in events:
        if event.event_id not in versions:
            continue
        footprint = choose_footprint(footprints.get(event.event_id, []), moment, None)
        snapshot = choose_snapshot(snapshots, started_at=event.started_at, moment=moment, year=None)
        sites: int | None = None
        holdings: dict[uuid.UUID, None] = {}
        if footprint is not None and snapshot is not None:
            reach = await _reached(session, footprint.row.footprint_id, snapshot.row.snapshot_id)
            links = _links(portfolio, event)
            minimum = default_minimum(event.kind, None)
            hit = [site for site, value in reach.values if _enough(value, minimum)]
            sites = len(hit)
            for site in hit:
                holdings.update(dict.fromkeys(_holdings_of(site, links)))
        chosen = choose_version(versions[event.event_id], moment)
        out.append(
            EventSummary(
                event,
                chosen,
                footprint,
                weakest(chosen, footprint, snapshot),
                sites,
                tuple(holdings),
            )
        )
    return out


async def view_event(
    session: AsyncSession,
    user_id: uuid.UUID,
    event_id: uuid.UUID,
    *,
    now: datetime,
    as_of: datetime | None = None,
    year: int | None = None,
    footprint_id: uuid.UUID | None = None,
    minimum: float | None = None,
    holdings_then: bool = False,
) -> ExposureView | None:
    """None when there is no such event at that moment."""

    moment = as_of or now
    event = await session.get(ExposureEventRow, event_id)
    if event is None or event.started_at > moment:
        return None
    versions = list(
        await session.scalars(select(EventVersionRow).where(EventVersionRow.event_id == event_id))
    )
    if not versions:
        return None
    footprints = list(
        await session.scalars(
            select(FootprintRow)
            .where(FootprintRow.event_id == event_id)
            .order_by(FootprintRow.source_updated_at.desc())
        )
    )
    snapshots = await _snapshots(session)
    footprint = choose_footprint(footprints, moment, footprint_id)
    snapshot = choose_snapshot(snapshots, started_at=event.started_at, moment=moment, year=year)
    lowest = default_minimum(event.kind, minimum)
    years = {s.reporting_year: False for s in snapshots}
    for s in snapshots:
        years[s.reporting_year] |= snapshot_available(s, moment)
    view = ExposureView(
        event=event,
        version=choose_version(versions, moment),
        as_of=as_of,
        footprint=footprint,
        footprints=[
            (row, record_evidence(row.source_updated_at, row.observed_at, moment))
            for row in footprints
        ],
        snapshot=snapshot,
        years=sorted(years.items(), reverse=True),
        minimum=lowest,
    )
    if footprint is None or snapshot is None:
        return view

    sites = await _load_sites(session, snapshot.row.snapshot_id)
    reach = await _reached(session, footprint.row.footprint_id, snapshot.row.snapshot_id)
    portfolio = await load_portfolio(session, user_id, then=as_of if holdings_then else None)
    links = _links(portfolio, event)
    hits = [
        SiteHit(site, value, _holdings_of(site, links))
        for site, value in reach.values
        if _enough(value, lowest)
    ]
    hits.sort(key=lambda h: (-(h.value or 0), h.site.name, h.site.facility_id))

    per_holding: dict[uuid.UUID, list[SiteHit]] = {}
    unmatched: dict[str, tuple[str, set[int]]] = {}
    for hit in hits:
        for holding_id in hit.holdings:
            per_holding.setdefault(holding_id, []).append(hit)
        for owner in hit.site.owners:
            if owner.normalized not in links:
                entry = unmatched.setdefault(owner.normalized, (owner.name, set()))
                entry[1].add(hit.site.facility_id)
    later = {
        m.holding_id for ms in links.values() for m in ms if as_of and m.confirmed_at > as_of
    } | {h.holding_id for h in portfolio.holdings if as_of and h.added_at > as_of}
    view.hits.extend(hits)
    view.holdings.extend(
        HoldingHit(
            holding,
            len(per_holding[holding.holding_id]),
            max((h.value for h in per_holding[holding.holding_id] if h.value), default=None),
            holding.holding_id in later,
        )
        for holding in portfolio.holdings
        if holding.holding_id in per_holding
    )
    view.holdings.sort(key=lambda h: (-(h.highest or 0), -h.sites, h.holding.normalized_name))
    view.unmatched.extend(
        sorted(
            (UnmatchedOwner(name, key, len(ids)) for key, (name, ids) in unmatched.items()),
            key=lambda o: (-o.sites, o.name),
        )
    )
    matched = {m.holding_id for m in portfolio.matches}
    coverage = Coverage(
        sites_in_year=len(sites),
        sites_without_location=sum(s.latitude is None for s in sites),
        sites_in_mapped_area=reach.in_area,
        sites_affected=len(hits),
        affected_without_owner=sum(not h.site.owners for h in hits),
        holdings=len(portfolio.holdings),
        holdings_without_match=sum(h.holding_id not in matched for h in portfolio.holdings),
    )
    return replace(view, coverage=coverage)


def industries_of(hits: Iterable[SiteHit]) -> list[tuple[str, str, int]]:
    counts: dict[tuple[str, str], int] = {}
    for hit in hits:
        key = industry(hit.site.naics_code)
        counts[key] = counts.get(key, 0) + 1
    return sorted(
        ((code, name, count) for (code, name), count in counts.items()),
        key=lambda item: (-item[2], item[1]),
    )
