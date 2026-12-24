"""Downloads the public records behind the exposure page (ADR-0105).

**This module never reads a holding or a match.** What it asks for depends only on the fixed rules
in ``policy``, on the public feeds themselves, and on two things the user asks for by hand: a past
earthquake by its USGS ID and another EPA year. A test compares its requests with and without
holdings.

It runs inside the API process, contacts nothing while the feature is off, and holds no database
transaction open during a download.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.core.clock import Clock
from trading_platform.core.geometry import IntensityGrid
from trading_platform.data_sources.directory_fetch import (
    FetchedBody,
    FetchError,
    HttpDirectoryFetcher,
    NotModified,
)
from trading_platform.data_sources.providers.epa import facilities as epa
from trading_platform.data_sources.providers.nhc import storms as nhc
from trading_platform.data_sources.providers.nws import alerts as nws
from trading_platform.data_sources.providers.usgs import earthquakes as usgs
from trading_platform.data_sources.registry import ProviderRegistry
from trading_platform.exposure import policy, store
from trading_platform.exposure.models import (
    ExposureEventRow,
    ExposureSettingsRow,
    SourceCheckRow,
)

logger = logging.getLogger(__name__)

_IDLE_SECONDS = 30.0
_MAX_WAITING = 5
_KEPT_REQUESTS = 20
_FORMAT_ERRORS = (
    epa.EpaFormatError,
    usgs.UsgsFormatError,
    nws.NwsFormatError,
    nhc.NhcFormatError,
)


class Fetcher(Protocol):
    async def fetch(self, url: str) -> FetchedBody | NotModified: ...


@dataclass(frozen=True)
class UserRequest:
    """Something the user asked to download. ``what`` is a public ID or a year, never a holding."""

    request_id: uuid.UUID
    kind: str  # "EARTHQUAKE" | "FACILITY_YEAR"
    what: str
    asked_at: datetime
    state: str = "WAITING"  # WAITING | RUNNING | DONE | FAILED
    message: str | None = None


class TooManyRequests(ValueError):
    """The queue is full."""


@dataclass
class Collector:
    session_factory: async_sessionmaker[AsyncSession]
    clock: Clock
    fetcher: Fetcher
    registry: ProviderRegistry
    _requests: list[UserRequest] = field(default_factory=list)
    _wake: dict[str, asyncio.Event] = field(default_factory=dict)
    #: sources being asked right now
    running: set[str] = field(default_factory=set)
    _asked: set[str] = field(default_factory=set)

    # -- the user's side -------------------------------------------------------------------------

    def requests(self) -> list[UserRequest]:
        return list(reversed(self._requests))

    def ask(self, kind: str, what: str) -> UserRequest:
        for known in self._requests:
            if (known.kind, known.what) == (kind, what) and known.state in ("WAITING", "RUNNING"):
                return known
        if sum(r.state in ("WAITING", "RUNNING") for r in self._requests) >= _MAX_WAITING:
            raise TooManyRequests("Several downloads are already waiting. Try again when one ends.")
        request = UserRequest(uuid.uuid4(), kind, what, self.clock.now())
        self._requests = [*self._requests, request][-_KEPT_REQUESTS:]
        self._event("requests").set()
        return request

    def check_now(self) -> None:
        """Ask the live feeds without waiting. EPA's list changes once a year: it is left out."""

        for source in (policy.USGS, policy.NWS, policy.NHC):
            self._asked.add(source)
        self.wake()

    def wake(self) -> None:
        """Look again now at what is due, e.g. because the feature was just turned on."""

        for source in policy.SOURCES:
            self._event(source).set()

    def _event(self, name: str) -> asyncio.Event:
        return self._wake.setdefault(name, asyncio.Event())

    def _set(self, request: UserRequest, **changes: Any) -> UserRequest:
        changed = replace(request, **changes)
        self._requests = [
            changed if r.request_id == request.request_id else r for r in self._requests
        ]
        return changed

    # -- the loops -------------------------------------------------------------------------------

    async def run(self, stop: asyncio.Event) -> None:
        """Each source has its own loop, so EPA's slow download does not hold up an earthquake."""

        tasks = [asyncio.create_task(self._watch(source)) for source in policy.SOURCES]
        tasks.append(asyncio.create_task(self._serve_requests()))
        try:
            await stop.wait()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _pause(self, name: str) -> None:
        event = self._event(name)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(event.wait(), _IDLE_SECONDS)
        event.clear()

    async def _watch(self, source: str) -> None:
        while True:
            try:
                asked = source in self._asked
                self._asked.discard(source)
                if await self.enabled() and (asked or await self.due(source)):
                    await self.collect(source)
            except SQLAlchemyError as exc:  # the database is away: nothing to do but wait
                logger.warning("exposure: the database did not answer (%s)", type(exc).__name__)
            except Exception:  # noqa: BLE001 - one bad round must not end collection for good
                logger.exception("exposure: collecting %s failed", source)
            await self._pause(source)

    async def _serve_requests(self) -> None:
        while True:
            waiting = next((r for r in self._requests if r.state == "WAITING"), None)
            if waiting is None:
                await self._pause("requests")
                continue
            await self.serve(waiting)

    async def serve(self, request: UserRequest) -> None:
        request = self._set(request, state="RUNNING")
        try:
            if request.kind == "EARTHQUAKE":
                message = await self.collect_one_quake(request.what)
            else:
                message = await self.collect_facilities(int(request.what))
        except (FetchError, *_FORMAT_ERRORS) as exc:
            missing = isinstance(exc, FetchError) and exc.status_code in (204, 404)
            text = "The source does not know that ID." if missing else _plain(exc)
            self._set(request, state="FAILED", message=text)
        except Exception:  # noqa: BLE001 - the user sees a failed request, the log has the cause
            logger.exception("exposure: a requested download failed")
            self._set(request, state="FAILED", message="It could not be saved. See the app's log.")
        else:
            self._set(request, state="DONE", message=message)

    async def enabled(self) -> bool:
        async with self.session_factory() as session:
            found = await session.scalar(
                select(ExposureSettingsRow.owner_user_id).where(ExposureSettingsRow.enabled)
            )
            return found is not None

    async def due(self, source: str) -> bool:
        async with self.session_factory() as session:
            check = await session.get(SourceCheckRow, source)
        if check is None:
            return True
        now = self.clock.now()
        waited = now - check.last_attempt_at
        if check.last_error is not None:
            return waited >= min(policy.RETRY_AFTER, policy.EVERY[source])
        return waited >= policy.EVERY[source]

    async def collect(self, source: str) -> None:
        """Ask one source and record how it went."""

        if not self.registry.get(source).enabled:
            return
        work: dict[str, Callable[[], Awaitable[dict[str, Any]]]] = {
            policy.EPA: self._newest_facilities,
            policy.USGS: self._quakes,
            policy.NWS: self._alerts,
            policy.NHC: self._storms,
        }
        error: str | None = None
        details: dict[str, Any] = {}
        self.running.add(source)
        try:
            details = await work[source]()
        except (FetchError, *_FORMAT_ERRORS) as exc:
            error = _plain(exc)
            logger.warning("exposure: %s did not deliver: %s", source, exc)
        finally:
            self.running.discard(source)
        async with self.session_factory() as session:
            await store.record_check(
                session, source, now=self.clock.now(), error=error, details=details
            )
            await session.commit()

    # -- downloads -------------------------------------------------------------------------------

    def _base(self, source: str) -> str:
        return self.registry.get(source).base_urls["rest"]

    async def _get(self, url: str) -> bytes:
        body = await self.fetcher.fetch(url)
        if isinstance(body, NotModified):  # pragma: no cover - no conditional request is sent
            raise FetchError("the source sent no content")
        return body.content

    async def _newest_facilities(self) -> dict[str, Any]:
        """The newest year is asked for, not assumed: EPA has been years behind."""

        base = self._base(policy.EPA)
        for year in range(self.clock.now().year, epa.FIRST_YEAR - 1, -1):
            count = epa.parse_count(await self._get(epa.count_url(base, year)))
            if count:
                await self.collect_facilities(year)
                return {"newest_year": year, "rows": count}
        raise epa.EpaFormatError("EPA lists no facilities for any year")

    async def collect_facilities(self, year: int) -> str:
        base = self._base(policy.EPA)
        count = epa.parse_count(await self._get(epa.count_url(base, year)))
        if count == 0:
            raise epa.EpaFormatError(f"EPA has no facilities for {year}.")
        url = epa.table_url(base, year)
        content = await self._get(url)
        facilities = await asyncio.to_thread(epa.parse_facilities, content, year)
        if len(facilities) != count:
            raise epa.EpaFormatError(
                f"EPA announced {count} facilities and sent {len(facilities)}; nothing was saved"
            )
        async with self.session_factory() as session:
            new = await store.save_facilities(
                session,
                year=year,
                url=url,
                content=content,
                facilities=facilities,
                now=self.clock.now(),
            )
            await session.commit()
        return f"{count:,} facilities for {year}" + ("" if new else ", unchanged")

    async def _quakes(self) -> dict[str, Any]:
        base = self._base(policy.USGS)
        quakes = [
            quake
            for quake in usgs.parse_feed(await self._get(usgs.feed_url(base)))
            if quake.has_shakemap and policy.in_region(quake.latitude, quake.longitude)
        ]
        async with self.session_factory() as session:
            check = await session.get(SourceCheckRow, policy.USGS)
        seen = dict((check.details if check else {}).get("read_at_update") or {})
        read: dict[str, str] = {}
        failed: list[str] = []
        for quake in quakes:
            stamp = quake.updated_at.isoformat()
            if seen.get(quake.event_id) != stamp:
                try:
                    await self.collect_one_quake(quake.event_id, everything=False)
                except (FetchError, usgs.UsgsFormatError) as exc:
                    logger.warning("exposure: earthquake %s: %s", quake.event_id, exc)
                    failed.append(quake.event_id)
                    continue
            read[quake.event_id] = stamp
        return {"events": len(quakes), "read_at_update": read, "failed": failed}

    async def collect_one_quake(self, event_id: str, *, everything: bool = True) -> str:
        """``everything``: also maps whose strongest shaking is below the usual threshold."""

        content = await self._get(usgs.event_url(self._base(policy.USGS), event_id))
        quake, products = usgs.parse_event(content)
        products = [p for p in products if p.status.upper() != "DELETE"]
        if not everything:
            strong = policy.SHAKEMAP_MIN_INTENSITY
            products = [p for p in products if p.max_intensity is None or p.max_intensity >= strong]
            if not products and not await self._known(quake.event_id):
                return "Too light to list"
        async with self.session_factory() as session:
            row_id = await store.save_event(
                session,
                kind="EARTHQUAKE",
                source_id=policy.USGS,
                source_event_id=quake.event_id,
                started_at=quake.happened_at,
                title=f"M{quake.magnitude:.1f} {quake.place}",
                latitude=quake.latitude,
                longitude=quake.longitude,
                details={
                    "magnitude": quake.magnitude,
                    "depth_km": quake.depth_km,
                    "status": quake.status,
                },
                source_updated_at=quake.updated_at,
                now=self.clock.now(),
            )
            await session.commit()
        saved = 0
        for product in products:
            saved += await self._shakemap(row_id, product)
        return f"M{quake.magnitude:.1f} {quake.place}: {len(products)} shaking maps, {saved} new"

    async def _known(self, event_id: str) -> bool:
        async with self.session_factory() as session:
            found = await session.scalar(
                select(ExposureEventRow.event_id).where(
                    ExposureEventRow.source_id == policy.USGS,
                    ExposureEventRow.source_event_id == event_id,
                )
            )
            return found is not None

    async def _shakemap(self, event_id: uuid.UUID, product: usgs.ShakeMapProduct) -> bool:
        async with self.session_factory() as session:
            if await store.has_footprint(session, event_id, product.product_id, product.updated_at):
                return False
        grid: IntensityGrid | None = None
        skipped: str | None = None
        digest: str | None = product.grid_sha256
        if product.grid_url is None:
            skipped = "USGS lists this version without a shaking grid."
        elif (product.grid_length or 0) > policy.MAX_DOWNLOAD_BYTES:
            size = round((product.grid_length or 0) / 1_000_000)
            skipped = f"The file is {size} MB, over this app's limit."
        else:
            content = await self._get(product.grid_url)
            digest = store.sha256(content)
            if product.grid_sha256 is not None and digest != product.grid_sha256:
                raise usgs.UsgsFormatError("a ShakeMap file does not match its published checksum")
            try:
                grid = await asyncio.to_thread(usgs.parse_grid, content)
            except usgs.UsgsFormatError as exc:
                skipped = f"The file could not be read: {exc}."
        async with self.session_factory() as session:
            await store.save_footprint(
                session,
                event_id=event_id,
                kind="SHAKEMAP",
                product_id=product.product_id,
                product_version=product.version,
                review_status=product.review_status,
                weight=product.weight,
                source_updated_at=product.updated_at,
                source_url=product.grid_url,
                content_sha256=digest,
                parser_version=usgs.PARSER_VERSION,
                skipped_reason=skipped,
                grid=grid,
                now=self.clock.now(),
            )
            await session.commit()
        return grid is not None

    async def _alerts(self) -> dict[str, Any]:
        url = nws.alerts_url(self._base(policy.NWS))
        page = nws.parse_alerts(await self._get(url))
        for alert in sorted(page.alerts, key=lambda a: a.sent_at):
            now = self.clock.now()
            async with self.session_factory() as session:
                first = await store.event_of_messages(session, [alert.alert_id, *alert.replaces])
                event_id = await store.save_event(
                    session,
                    kind="WEATHER_ALERT",
                    source_id=policy.NWS,
                    source_event_id=first or alert.alert_id,
                    source_message_id=alert.alert_id,
                    started_at=alert.starts_at,
                    ends_at=alert.ends_at,
                    title=alert.event,
                    details={
                        "headline": alert.headline,
                        "area": alert.area,
                        "severity": alert.severity,
                        "certainty": alert.certainty,
                        "office": alert.sender,
                    },
                    source_updated_at=alert.sent_at,
                    now=now,
                )
                await store.save_footprint(
                    session,
                    event_id=event_id,
                    kind="ALERT_AREA",
                    product_id=alert.alert_id,
                    source_updated_at=alert.sent_at,
                    source_url=f"{self._base(policy.NWS)}/alerts/{alert.alert_id}",
                    parser_version=nws.PARSER_VERSION,
                    areas=alert.areas,
                    now=now,
                )
                await session.commit()
        return {"with_area": len(page.alerts), "zone_only": page.zone_only}

    async def _storms(self) -> dict[str, Any]:
        storms = nhc.parse_storms(await self._get(nhc.storms_url(self._base(policy.NHC))))
        for storm in storms:
            async with self.session_factory() as session:
                kind = nhc.CLASSES.get(storm.classification, storm.classification)
                event_id = await store.save_event(
                    session,
                    kind="STORM",
                    source_id=policy.NHC,
                    source_event_id=storm.storm_id,
                    started_at=storm.updated_at,
                    title=f"{kind} {storm.name}",
                    latitude=storm.latitude,
                    longitude=storm.longitude,
                    details={
                        "wind_knots": storm.wind_knots,
                        "classification": kind,
                        "advisory": storm.advisory,
                    },
                    source_updated_at=storm.updated_at,
                    now=self.clock.now(),
                )
                await session.commit()
                product = f"{storm.storm_id}/wind"
                if await store.has_footprint(session, event_id, product, storm.updated_at):
                    continue
            areas = None
            digest = None
            skipped: str | None = "No current wind area was published with this advisory."
            if storm.wind_url is not None:
                content = await self._get(storm.wind_url)
                digest = store.sha256(content)
                areas = await asyncio.to_thread(nhc.parse_wind_extent, content)
                skipped = None if areas else "No winds of 34 knots or more in this advisory."
            async with self.session_factory() as session:
                await store.save_footprint(
                    session,
                    event_id=event_id,
                    kind="WIND_EXTENT",
                    product_id=product,
                    product_version=storm.advisory,
                    source_updated_at=storm.updated_at,
                    source_url=storm.wind_url,
                    content_sha256=digest,
                    parser_version=nhc.PARSER_VERSION,
                    skipped_reason=skipped,
                    areas=areas or None,
                    now=self.clock.now(),
                )
                await session.commit()
        return {"storms": len(storms)}


def _plain(exc: Exception) -> str:
    """A sentence for the page. FetchError and the format errors carry no secret and no holding."""

    if isinstance(exc, FetchError):
        if exc.status_code is not None:
            return f"The service answered with an error (HTTP {exc.status_code})."
        if exc.transient:
            return "The service could not be reached. Check the internet connection."
    text = str(exc)
    return text[:1].upper() + text[1:300]


def build_collector(
    session_factory: async_sessionmaker[AsyncSession], clock: Clock, registry: ProviderRegistry
) -> tuple[Collector, HttpDirectoryFetcher]:
    hosts = {
        address.split("/")[2]
        for source in policy.SOURCES
        for address in registry.get(source).base_urls.values()
    }
    fetcher = HttpDirectoryFetcher(
        allowed_hosts=hosts, user_agent=policy.USER_AGENT, max_bytes=policy.MAX_DOWNLOAD_BYTES
    )
    return Collector(session_factory, clock, fetcher, registry), fetcher
