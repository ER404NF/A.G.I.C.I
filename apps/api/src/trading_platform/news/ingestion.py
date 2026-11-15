"""Recording one sighting of one news item (M9.0, M9.9, M9.11, M9.15, M9.18).

``observe_item`` is the only way an item enters the store. Given what a collector fetched and the
item it parsed out of it, it:

1. keeps the sighting as an immutable raw observation (hash always; the bytes only where the
   source's copyright policy allows, M9.9)
2. normalizes the URL and the publisher's timestamps without guessing (``domain/``)
3. decides whether this is an item we already hold, from the same source only (M9.15)
4. creates the item and its first revision, or bumps ``last_observed_at``, or, when the published
   title or summary changed, adds a revision

It never overwrites evidence: ``first_observed_at`` is written once (it is what backtests use,
M9.0), every earlier version stays in ``news_revisions``, and an observation is never edited. A
sighting that arrives out of order (older than what we already hold) is recorded as an observation
and flagged, but cannot move the item's current state or its first-observation time.

The collector hands over bytes and parsed fields; nothing here fetches.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.news.domain.identity import (
    KnownItem,
    SameItem,
    content_hash,
    payload_hash,
    resolve_item,
    title_hash,
)
from trading_platform.news.domain.timestamps import normalize_timestamp
from trading_platform.news.domain.urls import UnsafeUrlError, canonicalize_url
from trading_platform.news.models import (
    RECORDED_STATUSES,
    NewsItem,
    NewsRevision,
    NewsSource,
    RawNewsObservation,
)

_OBSERVATION_NAMESPACE = uuid.UUID("7d1f4e9a-3c52-4b86-a0d7-91e5c2f84b13")
_REVISION_NAMESPACE = uuid.UUID("e4a07b53-1d98-4c26-8f35-6b2d9a017c4e")


def revision_id(news_id: uuid.UUID, number: int) -> uuid.UUID:
    """The id of one version of one item: derived, so the same version twice is the same row."""

    return uuid.uuid5(_REVISION_NAMESPACE, f"{news_id}|{number}")


OUT_OF_ORDER = "OBSERVED_OUT_OF_ORDER"


class UnknownSourceError(Exception):
    """The source is not registered, or is disabled."""


class InvalidItemError(ValueError):
    """The item cannot be stored as it is (it has no title)."""


class Outcome(StrEnum):
    NEW = "NEW"
    UNCHANGED = "UNCHANGED"
    REVISED = "REVISED"


@dataclass(frozen=True)
class IncomingItem:
    """An item as a collector parsed it: strings exactly as the publisher gave them."""

    title: str
    source_item_id: str | None = None
    url: str | None = None
    summary: str | None = None
    language: str | None = None
    published_at: str | None = None
    source_updated_at: str | None = None
    # tags the collector puts on the item (discovery: where it was found and what it may be used as)
    flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Fetch:
    """The sighting itself: where and when we got the bytes, and the bytes."""

    fetched_url: str
    fetched_at: datetime
    http_status: int
    payload: bytes
    content_type: str | None = None


@dataclass(frozen=True)
class ObservationResult:
    news_id: uuid.UUID
    outcome: Outcome
    revision_number: int
    observation_id: uuid.UUID
    flags: tuple[str, ...]


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    stripped = text.strip()
    return stripped or None


async def observe_item(
    session: AsyncSession,
    store: RawArtifactStore,
    source_id: str,
    item: IncomingItem,
    fetch: Fetch,
    *,
    record_unchanged: bool = True,
) -> ObservationResult:
    """``record_unchanged=False`` is for a poller that sees the same items every few minutes: an
    item that has not changed only has its ``last_observed_at`` moved, instead of gaining one more
    observation row per poll. A new item, a changed one and an out-of-order sighting are always
    recorded."""

    if fetch.fetched_at.tzinfo is None:
        raise ValueError("fetched_at must be timezone-aware")
    source = await session.get(NewsSource, source_id)
    if source is None or not source.enabled:
        raise UnknownSourceError(f"news source {source_id!r} is not registered or is disabled")
    title = _clean(item.title)
    if title is None:
        raise InvalidItemError("an item needs a title")
    source_item_id = _clean(item.source_item_id)
    summary = _clean(item.summary)

    flags: list[str] = list(item.flags)
    canonical: str | None = None
    if item.url is not None:
        try:
            parsed_url = canonicalize_url(item.url)
        except UnsafeUrlError:
            flags.append("URL_REFUSED")  # never stored: it could be a hostile scheme
        else:
            canonical = parsed_url.url
            flags.extend(parsed_url.flags)
    published = normalize_timestamp(
        item.published_at,
        declared_timezone=source.declared_timezone,
        observed_at=fetch.fetched_at,
    )
    updated = normalize_timestamp(
        item.source_updated_at,
        declared_timezone=source.declared_timezone,
        observed_at=fetch.fetched_at,
    )
    if item.published_at is not None:
        flags.extend(f"PUBLISHED_{f}" for f in published.flags)
    if item.source_updated_at is not None:
        flags.extend(f"UPDATED_{f}" for f in updated.flags)

    sha = payload_hash(fetch.payload)
    identity = source_item_id or canonical or ""
    observation_id = uuid.uuid5(
        _OBSERVATION_NAMESPACE, f"{source_id}|{identity}|{sha}|{fetch.fetched_at.isoformat()}"
    )

    async def record_sighting() -> None:
        """The sighting, immutable. The hash always; the bytes only where rights permit (M9.9)."""

        payload_ref: str | None = None
        if source.copyright_policy == "STORE_PAYLOAD":
            artifact = store.put(
                fetch.payload,
                source=f"news:{source_id}",
                source_url=fetch.fetched_url,
                retrieved_at=fetch.fetched_at,
                http_status=fetch.http_status,
                content_type=fetch.content_type,
            )
            payload_ref = artifact.storage_path
        await session.execute(
            insert(RawNewsObservation)
            .values(
                observation_id=observation_id,
                source_id=source_id,
                source_item_id=source_item_id,
                fetched_url=fetch.fetched_url,
                fetched_at=fetch.fetched_at,
                http_status=fetch.http_status,
                content_type=fetch.content_type,
                payload_sha256=sha,
                byte_length=len(fetch.payload),
                payload_ref=payload_ref,
            )
            .on_conflict_do_nothing(index_elements=["observation_id"])
        )

    # 1. is it an item we already hold? (candidates are this source's items only)
    conditions = []
    if source_item_id is not None:
        conditions.append(NewsItem.source_item_id == source_item_id)
    if canonical is not None:
        conditions.append(NewsItem.canonical_url == canonical)
    candidates = (
        []
        if not conditions
        else (
            await session.execute(
                select(NewsItem).where(NewsItem.source_id == source_id, or_(*conditions))
            )
        )
        .scalars()
        .all()
    )
    resolution = resolve_item(
        source_id,
        source_item_id,
        canonical,
        [
            KnownItem(str(c.news_id), c.source_id, c.source_item_id, c.canonical_url)
            for c in candidates
        ],
    )
    new_content_hash = content_hash(title, summary)

    if resolution.verdict is SameItem.NEW:
        await record_sighting()
        news_id = uuid.uuid4()
        session.add(
            NewsItem(
                news_id=news_id,
                source_id=source_id,
                source_item_id=source_item_id,
                canonical_url=canonical,
                title=title,
                summary=summary,
                language=_clean(item.language),
                published_at=published.utc,
                published_at_original=published.original or None,
                published_at_confidence=published.confidence.value,
                source_updated_at=updated.utc,
                first_observed_at=fetch.fetched_at,
                last_observed_at=fetch.fetched_at,
                authority_class=source.authority_class,
                content_hash=new_content_hash,
                title_hash=title_hash(title),
                status="ACTIVE",
                current_revision=1,
                flags=sorted(set(flags)),
            )
        )
        await session.flush()
        session.add(
            NewsRevision(
                news_revision_id=revision_id(news_id, 1),
                news_id=news_id,
                revision_number=1,
                observed_at=fetch.fetched_at,
                title=title,
                summary=summary,
                content_hash=new_content_hash,
                source_updated_at=updated.utc,
                observation_id=observation_id,
                status="ACTIVE",
            )
        )
        await session.flush()
        return ObservationResult(news_id, Outcome.NEW, 1, observation_id, tuple(sorted(set(flags))))

    existing = next(c for c in candidates if str(c.news_id) == resolution.news_id)
    news_id = existing.news_id
    if fetch.fetched_at < existing.last_observed_at:
        # an older sighting arriving late: kept as an observation, but it cannot change the item
        await record_sighting()
        merged = sorted({*existing.flags, OUT_OF_ORDER})
        existing.flags = merged
        await session.flush()
        return ObservationResult(
            news_id, Outcome.UNCHANGED, existing.current_revision, observation_id, (OUT_OF_ORDER,)
        )

    existing.last_observed_at = fetch.fetched_at
    if new_content_hash == existing.content_hash:
        if record_unchanged:
            await record_sighting()
        await session.flush()
        return ObservationResult(
            news_id, Outcome.UNCHANGED, existing.current_revision, observation_id, ()
        )

    await record_sighting()
    revision_number = existing.current_revision + 1
    # a publisher editing the text of an item is an update; a status a person recorded (correction,
    # retraction, deletion) stays until a person records another, however the text then changes
    next_status = existing.status if existing.status in RECORDED_STATUSES else "UPDATED"
    session.add(
        NewsRevision(
            news_revision_id=revision_id(news_id, revision_number),
            news_id=news_id,
            revision_number=revision_number,
            observed_at=fetch.fetched_at,
            title=title,
            summary=summary,
            content_hash=new_content_hash,
            source_updated_at=updated.utc,
            observation_id=observation_id,
            status=next_status,
        )
    )
    existing.title = title
    existing.summary = summary
    existing.content_hash = new_content_hash
    existing.title_hash = title_hash(title)
    existing.source_updated_at = updated.utc or existing.source_updated_at
    existing.current_revision = revision_number
    existing.status = next_status
    await session.flush()
    return ObservationResult(news_id, Outcome.REVISED, revision_number, observation_id, ())
