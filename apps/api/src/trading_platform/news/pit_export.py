"""Point-in-time export (M9.42 step 39): everything this system knew about the news at one moment,
as files a research job can read without being able to see the future.

``export_as_of(session, as_of, out)`` writes a directory:

* ``items.jsonl``       every item first seen by ``as_of``: where it came from, when the publisher
                        says it was published (a claim, with how far it can be trusted) and the
                        version of it that stood at ``as_of``
* ``revisions.jsonl``   every version observed by ``as_of``, so a correction or retraction keeps the
                        time it became available and the original claim stays on record
* ``events.jsonl``      the replay stream (M9.28) up to ``as_of``: an event becoming known, its item
                        changing, a link being added or retracted, each at the moment it happened
* ``event_items.jsonl`` which items an event holds
* ``scheduled.jsonl``   every calendar revision recorded by ``as_of`` (a calendar revised later is
                        not read back into the past)
* ``manifest.json``     the contract, ``as_of``, the files with their SHA-256 and record counts, and
                        one hash for the whole dataset

Every record carries ``available_at``, the moment this system could first have used it. Nothing
available after ``as_of`` is written, and the writer asserts it again before a file is kept
(``assert_no_lookahead``: M9.14's hard failure). The files are deterministic: the same database and
the same ``as_of`` give the same bytes, so a dataset is identified by its hash. ``verify_export``
re-reads a directory and reports anything that does not hold.

What is not exported: raw payload bytes (copyright policy, ADR-0032), anything first seen after
``as_of``, and the present state of anything that changed after it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from trading_platform.news.domain.availability import LeakageError, assert_no_lookahead
from trading_platform.news.entity_resolver import RESOLVER_VERSION
from trading_platform.news.models import (
    MarketEvent,
    MarketEventNews,
    NewsItem,
    NewsRevision,
    ScheduledEvent,
    ScheduledEventRevision,
)
from trading_platform.news.replay import Position, replay
from trading_platform.news.taxonomy import TAXONOMY_VERSION

CONTRACT = "agici.news-pit/1"
BATCH = 2000
FILES = (
    "items.jsonl",
    "revisions.jsonl",
    "events.jsonl",
    "event_items.jsonl",
    "scheduled.jsonl",
)
MANIFEST = "manifest.json"
EXCLUDED = (
    "raw payload bytes (the copyright policy keeps the headline, snippet, link and fingerprint)",
    "items first observed after as_of",
    "versions, links, retractions and calendar revisions recorded after as_of",
    "the present state of anything that changed after as_of",
)
NOTE = (
    "available_at is when this system first knew, in UTC; an item imported in bulk is knowable "
    "only from the import, not from when it was published (ADR-0029). Item-level 'title', "
    "'summary' and 'status' are the version that stood at as_of."
)


class ExportError(Exception):
    """The export cannot be written (a directory in the way, a naive time)."""


def jsonable(value: Any) -> Any:
    """Plain JSON from what the models and the replay stream carry; times in UTC."""

    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ExportError("a naive time cannot be exported")
        return value.astimezone(UTC).isoformat()
    if isinstance(value, uuid.UUID | Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        items = [jsonable(v) for v in value]
        return sorted(items, key=str) if isinstance(value, set | frozenset) else items
    return value


def line(record: dict[str, Any]) -> bytes:
    """One record as one line: sorted keys, no spaces, ASCII; the bytes depend on the data only."""

    return (json.dumps(jsonable(record), sort_keys=True, separators=(",", ":")) + "\n").encode()


@dataclass
class _Writer:
    """Writes one file and hashes it as it goes; also remembers every record's availability."""

    path: Path
    name: str
    availability: list[tuple[str, datetime]] = field(default_factory=list)
    records: int = 0
    _hash: Any = field(default_factory=hashlib.sha256)

    def write(self, handle: Any, ref: str, available_at: datetime, record: dict[str, Any]) -> None:
        data = line({**record, "available_at": available_at})
        handle.write(data)
        self._hash.update(data)
        self.records += 1
        self.availability.append((f"{self.name}:{ref}", available_at))

    @property
    def sha256(self) -> str:
        return str(self._hash.hexdigest())


async def _items(
    session: AsyncSession, as_of: datetime
) -> AsyncIterator[tuple[str, datetime, dict[str, Any]]]:
    after: tuple[datetime, uuid.UUID] | None = None
    while True:
        statement = select(NewsItem).where(NewsItem.first_observed_at <= as_of)
        if after is not None:
            moment, news_id = after
            statement = statement.where(
                (NewsItem.first_observed_at > moment)
                | ((NewsItem.first_observed_at == moment) & (NewsItem.news_id > news_id))
            )
        items = list(
            (
                await session.execute(
                    statement.order_by(NewsItem.first_observed_at, NewsItem.news_id).limit(BATCH)
                )
            )
            .scalars()
            .all()
        )
        if not items:
            return
        held: dict[uuid.UUID, list[NewsRevision]] = {}
        for revision in (
            (
                await session.execute(
                    select(NewsRevision)
                    .where(
                        NewsRevision.news_id.in_([i.news_id for i in items]),
                        NewsRevision.observed_at <= as_of,
                    )
                    .order_by(NewsRevision.revision_number)
                )
            )
            .scalars()
            .all()
        ):
            held.setdefault(revision.news_id, []).append(revision)
        for item in items:
            versions = held.get(item.news_id, [])
            stood = versions[-1] if versions else None
            yield (
                str(item.news_id),
                item.first_observed_at,
                {
                    "news_id": item.news_id,
                    "source_id": item.source_id,
                    "authority_class": item.authority_class,
                    "source_item_id": item.source_item_id,
                    "canonical_url": item.canonical_url,
                    "language": item.language,
                    "published_at": item.published_at,
                    "published_at_confidence": item.published_at_confidence,
                    "availability": "LIVE",
                    "revision_number": None if stood is None else stood.revision_number,
                    "versions": len(versions),
                    "title": None if stood is None else stood.title,
                    "summary": None if stood is None else stood.summary,
                    "status": None if stood is None else stood.status,
                },
            )
        last = items[-1]
        after = (last.first_observed_at, last.news_id)
        if len(items) < BATCH:
            return


async def _revisions(
    session: AsyncSession, as_of: datetime
) -> AsyncIterator[tuple[str, datetime, dict[str, Any]]]:
    after: tuple[datetime, uuid.UUID] | None = None
    while True:
        statement = select(NewsRevision).where(NewsRevision.observed_at <= as_of)
        if after is not None:
            moment, revision_id = after
            statement = statement.where(
                (NewsRevision.observed_at > moment)
                | (
                    (NewsRevision.observed_at == moment)
                    & (NewsRevision.news_revision_id > revision_id)
                )
            )
        rows = list(
            (
                await session.execute(
                    statement.order_by(
                        NewsRevision.observed_at, NewsRevision.news_revision_id
                    ).limit(BATCH)
                )
            )
            .scalars()
            .all()
        )
        for r in rows:
            yield (
                str(r.news_revision_id),
                r.observed_at,
                {
                    "news_revision_id": r.news_revision_id,
                    "news_id": r.news_id,
                    "revision_number": r.revision_number,
                    "title": r.title,
                    "summary": r.summary,
                    "status": r.status,
                    "basis": r.basis,
                    "note": r.note,
                    "content_hash": r.content_hash,
                    "source_updated_at": r.source_updated_at,
                },
            )
        if len(rows) < BATCH:
            return
        after = (rows[-1].observed_at, rows[-1].news_revision_id)


async def _events(
    session: AsyncSession, as_of: datetime
) -> AsyncIterator[tuple[str, datetime, dict[str, Any]]]:
    after: Position | None = None
    while True:
        entries = await replay(session, end=as_of, after=after, limit=BATCH)
        for entry in entries:
            yield (
                f"{entry.kind.value}:{entry.ref}",
                entry.at,
                {
                    "kind": entry.kind.value,
                    "ref": entry.ref,
                    "event_id": entry.event_id,
                    **entry.data,
                },
            )
        if len(entries) < BATCH:
            return
        after = entries[-1].position


async def _event_items(
    session: AsyncSession, as_of: datetime
) -> AsyncIterator[tuple[str, datetime, dict[str, Any]]]:
    rows = (
        await session.execute(
            select(
                MarketEventNews.event_id,
                MarketEventNews.news_id,
                MarketEvent.first_public_observed_at,
                MarketEvent.primary_source_news_id,
            )
            .join(MarketEvent, MarketEvent.event_id == MarketEventNews.event_id)
            .where(MarketEvent.first_public_observed_at <= as_of)
            .order_by(
                MarketEvent.first_public_observed_at,
                MarketEventNews.event_id,
                MarketEventNews.news_id,
            )
        )
    ).all()
    for event_id, news_id, known_at, primary in rows:
        yield (
            f"{event_id}:{news_id}",
            known_at,
            {"event_id": event_id, "news_id": news_id, "is_primary": news_id == primary},
        )


async def _scheduled(
    session: AsyncSession, as_of: datetime
) -> AsyncIterator[tuple[str, datetime, dict[str, Any]]]:
    rows = (
        await session.execute(
            select(ScheduledEventRevision, ScheduledEvent)
            .join(
                ScheduledEvent,
                ScheduledEvent.scheduled_event_id == ScheduledEventRevision.scheduled_event_id,
            )
            .where(ScheduledEventRevision.observed_at <= as_of)
            .order_by(
                ScheduledEventRevision.observed_at,
                ScheduledEvent.calendar_key,
                ScheduledEventRevision.revision_number,
            )
        )
    ).all()
    for revision, entry in rows:
        yield (
            f"{entry.calendar_key}#{revision.revision_number}",
            revision.observed_at,
            {
                "calendar_key": entry.calendar_key,
                "title": entry.title,
                "expected_event_type": entry.expected_event_type,
                "issuer_id": entry.issuer_id,
                "revision_number": revision.revision_number,
                "window_start": revision.window_start,
                "window_end": revision.window_end,
                "time_precision": revision.time_precision,
                "status": revision.status,
                "basis": revision.basis,
                "source_url": revision.source_url,
                "source_published_at": revision.source_published_at,
                "note": revision.note,
            },
        )


_SOURCES: dict[
    str, Callable[[AsyncSession, datetime], AsyncIterator[tuple[str, datetime, dict[str, Any]]]]
] = {
    "items.jsonl": _items,
    "revisions.jsonl": _revisions,
    "events.jsonl": _events,
    "event_items.jsonl": _event_items,
    "scheduled.jsonl": _scheduled,
}


def _aware(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ExportError("as_of must include a time zone")
    return moment.astimezone(UTC)


def _discard(out: Path) -> None:
    for name in (*FILES, MANIFEST):
        (out / name).unlink(missing_ok=True)
    try:
        out.rmdir()
    except OSError:
        pass  # something else is in it: not ours to remove


def _empty_target(out: Path) -> None:
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise ExportError(f"{out} already exists and is not empty: an export is never overwritten")
    out.mkdir(parents=True, exist_ok=True)


async def export_as_of(session: AsyncSession, as_of: datetime, out: Path) -> dict[str, Any]:
    """Write the dataset for ``as_of`` into the empty directory ``out``; returns the manifest."""

    cutoff = _aware(as_of)
    _empty_target(out)
    try:
        return await _write(session, cutoff, out)
    except BaseException:
        _discard(out)  # a dataset that failed is not left half written, for someone to read
        raise


async def _write(session: AsyncSession, cutoff: datetime, out: Path) -> dict[str, Any]:
    manifest_files: dict[str, dict[str, Any]] = {}
    checked = 0
    latest: datetime | None = None
    for name in FILES:
        writer = _Writer(out / name, name)
        with writer.path.open("wb") as handle:
            async for ref, available_at, record in _SOURCES[name](session, cutoff):
                writer.write(handle, ref, available_at, record)
        # a hard failure, not a warning: nothing available after as_of may be in a dataset for as_of
        assert_no_lookahead(writer.availability, cutoff)
        checked += writer.records
        if writer.availability:
            newest = max(at for _ref, at in writer.availability)
            latest = newest if latest is None else max(latest, newest)
        manifest_files[name] = {"records": writer.records, "sha256": writer.sha256}
    manifest = {
        "contract": CONTRACT,
        "as_of": cutoff.isoformat(),
        "taxonomy_version": TAXONOMY_VERSION,
        "resolver_version": RESOLVER_VERSION,
        "availability": "LIVE",
        "note": NOTE,
        "excluded": list(EXCLUDED),
        "lookahead": {
            "checked": checked,
            "latest_available_at": None if latest is None else jsonable(latest),
            "result": "passed",
        },
        "files": manifest_files,
        "dataset_sha256": dataset_hash(manifest_files),
    }
    (out / MANIFEST).write_bytes((json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode())
    return manifest


def dataset_hash(files: dict[str, dict[str, Any]]) -> str:
    """One hash for the dataset: the file names with their hashes, in name order."""

    text = "\n".join(f"{name}:{files[name]['sha256']}" for name in sorted(files))
    return hashlib.sha256(text.encode()).hexdigest()


def verify_export(directory: Path) -> list[str]:
    """What does not hold in an export directory; empty means it is whole and honest."""

    manifest_path = directory / MANIFEST
    if not manifest_path.is_file():
        return [f"{MANIFEST} is missing"]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        as_of = datetime.fromisoformat(manifest["as_of"])
        listed = dict(manifest["files"])
    except (ValueError, KeyError, TypeError) as exc:
        return [f"{MANIFEST} cannot be read ({type(exc).__name__}: {exc})"]
    problems: list[str] = []
    if manifest.get("contract") != CONTRACT:
        problems.append(f"the contract is {manifest.get('contract')!r}, expected {CONTRACT!r}")
    if as_of.tzinfo is None:
        problems.append("as_of has no time zone")
        return problems
    for name in FILES:
        if name not in listed:
            problems.append(f"{name} is not in the manifest")
    for name in sorted(set(listed) - set(FILES)):
        problems.append(f"{name} is in the manifest but is not part of the contract")
    for path in sorted(directory.iterdir()):
        if path.name != MANIFEST and path.name not in listed:
            problems.append(f"{path.name} is in the directory but not in the manifest")
    seen: list[tuple[str, datetime]] = []
    for name, entry in sorted(listed.items()):
        path = directory / name
        if not path.is_file():
            problems.append(f"{name} is missing")
            continue
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != entry.get("sha256"):
            problems.append(f"{name} does not match its hash")
        rows = data.splitlines()
        if len(rows) != entry.get("records"):
            problems.append(
                f"{name} has {len(rows)} records, the manifest says {entry.get('records')}"
            )
        previous: datetime | None = None
        for number, raw in enumerate(rows, start=1):
            try:
                available = datetime.fromisoformat(json.loads(raw)["available_at"])
            except (ValueError, KeyError, TypeError):
                problems.append(f"{name} line {number} has no readable available_at")
                continue
            if available.tzinfo is None:
                problems.append(f"{name} line {number} has a time with no zone")
                continue
            if previous is not None and available < previous:
                problems.append(f"{name} line {number} is out of order")
            previous = available
            seen.append((f"{name} line {number}", available))
    try:
        assert_no_lookahead(seen, as_of)
    except LeakageError as exc:
        problems.append(str(exc))
    if dataset_hash({n: e for n, e in listed.items() if "sha256" in e}) != manifest.get(
        "dataset_sha256"
    ):
        problems.append("the dataset hash does not match the file hashes")
    return problems


__all__ = [
    "CONTRACT",
    "FILES",
    "MANIFEST",
    "ExportError",
    "dataset_hash",
    "export_as_of",
    "jsonable",
    "line",
    "verify_export",
]
