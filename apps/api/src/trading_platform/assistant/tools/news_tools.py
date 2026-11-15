"""The assistant's news and calendar tools (M10.12, M10.24, M10.25, M10.26): ``get_news_events``,
``get_event_sources`` and ``get_scheduled_events``.

They read what M9 already built and add nothing of their own to it. The events come back as the M9
evidence document (``agici.evidence/1``, ADR-0043): ids to cite, who published each item and the
authority class, when the publisher said it and when this system first knew, the correction state,
and every string from outside under ``untrusted``. M10 never strips the first-observed or correction
information (M10.24).

* **Point in time is the tool's job** (M10.27). The decision time is ``context.as_of`` when the turn
  is point-in-time and the application clock otherwise; nothing first observed, linked, revised or
  recorded after it is in a result, and the model cannot pass a time of its own.
* **Source priority** (M10.25): items of an event are ordered primary official source first, then
  any other official source, then publishers, then aggregators and the rest, each group oldest
  first; the model is not left to guess authority from a brand name, it is given the authority
  class.
* **Bounded** (M10.30): a result that would be too large drops the OLDEST events (or, for one event,
  the LAST items in priority order) and says how many it dropped, so the model knows it is looking
  at part of the picture and can ask for less.
* **Authorized** (ADR-0052): an id the user may not see (a missing instrument, an event first
  observed after the decision time) is refused before anything is read.

Free text on the calendar (a title, a basis, a note, a link) is cleaned and kept under ``untrusted``
exactly like text from a publisher: a person typed it, but it is still text, not an instruction.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.assistant import permissions
from trading_platform.assistant.tools.common import decision_time, json_size, untrusted, utc
from trading_platform.assistant.tools.registry import ToolContext, ToolRegistry, ToolSpec
from trading_platform.news.event_queries import instrument_ids_for
from trading_platform.news.evidence import (
    EvidencePackage,
    ItemEvidence,
    build_evidence,
    events_for_instrument,
)
from trading_platform.news.models import MarketEvent
from trading_platform.news.schedule import ScheduledView, list_scheduled
from trading_platform.news.taxonomy import EVENT_TYPES

SessionFactory = async_sessionmaker[AsyncSession]

DEFAULT_EVENTS = 10
MAX_EVENTS = 20
DEFAULT_SCHEDULED = 15
MAX_SCHEDULED = 30
NEWS_BYTES = 48_000
SOURCES_BYTES = 32_000
SCHEDULE_BYTES = 32_000
SOURCE_ORDER_NOTE = (
    "Items of an event are ordered primary official source first, then other official sources, "
    "then publishers, then aggregators and the rest; within a group, oldest first."
)
MAX_TITLE = 300
MAX_TEXT = 500
MAX_URL = 2000

UUID = {"type": "string", "format": "uuid"}


def source_rank(item: ItemEvidence) -> int:
    """M10.25: how a source ranks for a factual question about an event (lower is better)."""

    if item.is_primary and item.is_official:
        return 0
    if item.is_official:
        return 1
    if item.authority_class == "NEWS_PUBLISHER":
        return 2
    return 3


def prioritize(package: EvidencePackage) -> None:
    for record in package.records:
        record.items.sort(
            key=lambda item: (source_rank(item), item.first_observed_at, item.news_id)
        )


def fit_events(package: EvidencePackage, *, budget: int) -> dict[str, Any]:
    """The evidence document as a result that fits ``budget`` bytes, saying what it left out.

    Older events go first (the newest are the most relevant); if one event alone is too big its
    lowest-priority items go. Nothing is cut inside a field: a cut would be a partial claim that
    looks whole.
    """

    omitted_events = 0
    omitted_items: dict[str, int] = {}

    def envelope() -> dict[str, Any]:
        return {
            "evidence": package.model_dump(mode="json"),
            "events_omitted_older": omitted_events,
            "items_omitted": dict(omitted_items),
            "order": SOURCE_ORDER_NOTE,
        }

    body = envelope()
    while json_size(body) > budget and len(package.records) > 1:
        package.records.pop(0)
        omitted_events += 1
        body = envelope()
    if json_size(body) > budget and package.records:
        record = package.records[0]
        dropped = 0
        while json_size(body) > budget and record.items:
            record.items.pop()
            dropped += 1
            omitted_items[record.evidence_id] = dropped
            body = envelope()
    return body


# -- get_news_events ----------------------------------------------------------------------------
def _news_events(sessions: SessionFactory) -> ToolSpec:
    async def authorize(arguments: Mapping[str, Any], context: ToolContext) -> bool:
        async with sessions() as session:
            return (
                await instrument_ids_for(session, uuid.UUID(arguments["instrument_id"]))
            ) is not None

    async def execute(arguments: Mapping[str, Any], context: ToolContext) -> Mapping[str, Any]:
        when = decision_time(context)
        limit = int(arguments.get("limit", DEFAULT_EVENTS))
        async with sessions() as session:
            events = await events_for_instrument(
                session, uuid.UUID(arguments["instrument_id"]), when, limit
            )
            if events is None:
                raise LookupError("the instrument is gone")
            package = await build_evidence(session, events, when)
        prioritize(package)
        return fit_events(package, budget=NEWS_BYTES)

    return ToolSpec(
        name="get_news_events",
        version="1.0.0",
        description=(
            "The newest market events about one instrument, with the news items behind each: who "
            "published them, their authority class, when the publisher said it and when this "
            "system first knew, whether they were later corrected or retracted, and an evidence_id "
            "to cite. "
            "Only events known at the time of the question are returned."
        ),
        parameters={
            "type": "object",
            "properties": {
                "instrument_id": {**UUID, "description": "The instrument to read events for."},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_EVENTS,
                    "description": f"How many events, newest first (default {DEFAULT_EVENTS}).",
                },
            },
            "required": ["instrument_id"],
            "additionalProperties": False,
        },
        execute=execute,
        authorize=authorize,
        timeout_ms=8000,
        max_result_bytes=NEWS_BYTES,
        required_permissions=(permissions.NEWS_READ,),
        honors_as_of=True,
    )


# -- get_event_sources --------------------------------------------------------------------------
def _event_sources(sessions: SessionFactory) -> ToolSpec:
    async def authorize(arguments: Mapping[str, Any], context: ToolContext) -> bool:
        async with sessions() as session:
            event = await session.get(MarketEvent, uuid.UUID(arguments["event_id"]))
            return event is not None and event.first_public_observed_at <= decision_time(context)

    async def execute(arguments: Mapping[str, Any], context: ToolContext) -> Mapping[str, Any]:
        when = decision_time(context)
        async with sessions() as session:
            event = await session.get(MarketEvent, uuid.UUID(arguments["event_id"]))
            if event is None:
                raise LookupError("the event is gone")
            package = await build_evidence(session, [event], when)
        prioritize(package)
        return fit_events(package, budget=SOURCES_BYTES)

    return ToolSpec(
        name="get_event_sources",
        version="1.0.0",
        description=(
            "Every news item known about one market event, primary official source first, each "
            "with its publisher, authority class, publication and first-observed times, correction "
            "state "
            "and an evidence_id to cite. Use it to see who reported an event and how reliable the "
            "source is, from the authority class and not from the publisher's name."
        ),
        parameters={
            "type": "object",
            "properties": {"event_id": {**UUID, "description": "The market event."}},
            "required": ["event_id"],
            "additionalProperties": False,
        },
        execute=execute,
        authorize=authorize,
        timeout_ms=5000,
        max_result_bytes=SOURCES_BYTES,
        required_permissions=(permissions.NEWS_READ,),
        honors_as_of=True,
    )


# -- get_scheduled_events -----------------------------------------------------------------------
def schedule_evidence_id(view: ScheduledView) -> str:
    return f"schedule:{view.event.scheduled_event_id}@{view.current.revision_number}"


def scheduled_entry(view: ScheduledView) -> dict[str, Any]:
    current = view.current
    return {
        "evidence_id": schedule_evidence_id(view),
        "calendar_key": view.event.calendar_key,
        "expected_event_type": view.event.expected_event_type,
        "status": current.status,
        "time_precision": current.time_precision,
        "window_start": utc(current.window_start),
        "window_end": utc(current.window_end) if current.window_end else None,
        "revision_number": current.revision_number,
        "revisions_known": len(view.history),
        # when this system recorded this version: the earliest a view can show it (M9.22)
        "recorded_at": utc(current.observed_at),
        "untrusted": {
            "title": untrusted(view.event.title, MAX_TITLE),
            "basis": untrusted(current.basis, MAX_TEXT),
            "note": untrusted(current.note, MAX_TEXT),
            "source_url": untrusted(current.source_url, MAX_URL),
            "issuer_name": untrusted(view.issuer_name, MAX_TITLE),
        },
    }


def _scheduled(sessions: SessionFactory) -> ToolSpec:
    async def execute(arguments: Mapping[str, Any], context: ToolContext) -> Mapping[str, Any]:
        when = decision_time(context)
        limit = int(arguments.get("limit", DEFAULT_SCHEDULED))
        starts_after = (
            datetime.fromisoformat(arguments["starts_after"])
            if "starts_after" in arguments
            else when
        )
        starts_before = (
            datetime.fromisoformat(arguments["starts_before"])
            if "starts_before" in arguments
            else None
        )
        async with sessions() as session:
            views = await list_scheduled(
                session,
                as_of=when,
                window_from=starts_after,
                window_to=starts_before,
                expected_event_type=arguments.get("event_type"),
                include_cancelled=False,
                limit=limit,
            )
        more = len(views) > limit
        entries = [scheduled_entry(view) for view in views[:limit]]
        omitted = 0

        def body() -> dict[str, Any]:
            return {
                "as_of": utc(when),
                "entries": entries,
                "more_exist": more or omitted > 0,
                "entries_omitted_for_size": omitted,
                "note": (
                    "Soonest first, as this system recorded the calendar by the time of the "
                    "question. A time is what a source said when it was recorded, not a promise."
                ),
            }

        while json_size(body()) > SCHEDULE_BYTES and len(entries) > 1:
            entries.pop()
            omitted += 1
        return body()

    return ToolSpec(
        name="get_scheduled_events",
        version="1.0.0",
        description=(
            "Upcoming scheduled events (central bank meetings, data releases, expected reports) as "
            "this system recorded the calendar at the time of the question, soonest first, each "
            "with its time or window, how firm it is, and whether it moved. Cancelled entries are "
            "left out."
        ),
        parameters={
            "type": "object",
            "properties": {
                "starts_after": {
                    "type": "string",
                    "format": "date-time",
                    "description": "Only entries scheduled at or after this time (default: now).",
                },
                "starts_before": {
                    "type": "string",
                    "format": "date-time",
                    "description": "Only entries scheduled at or before this time.",
                },
                "event_type": {
                    "type": "string",
                    "enum": list(EVENT_TYPES),
                    "description": "Only entries expected to become this type of event.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_SCHEDULED,
                    "description": f"How many entries (default {DEFAULT_SCHEDULED}).",
                },
            },
            "additionalProperties": False,
        },
        execute=execute,
        timeout_ms=5000,
        max_result_bytes=SCHEDULE_BYTES,
        required_permissions=(permissions.CALENDAR_READ,),
        honors_as_of=True,
    )


def register_news_tools(registry: ToolRegistry, sessions: SessionFactory) -> None:
    """Add the three M9-backed tools to ``registry``."""

    for spec in (_news_events(sessions), _event_sources(sessions), _scheduled(sessions)):
        registry.register(spec)
