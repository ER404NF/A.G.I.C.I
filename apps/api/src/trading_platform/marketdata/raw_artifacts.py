"""Raw provider artifacts with bounded retention (CLOSEOUT 04-08; M4.54, M4.62, M4.126; ADR-0086).

Every REST answer a backfill parsed is kept exactly as received, gzip-compressed, under
``data/raw/market_data/`` (M4.54), so a provider's own words can be re-read when a bar is doubted.
This module is the file half and the retention rule; the manifest rows live in PostgreSQL
(``market_data_raw_artifacts``).

* **Content addressed and atomic.** The file name is the SHA-256 of the uncompressed body; it is
  written to a temp file and renamed into place, so a crash leaves no half file and a repeated
  answer is one file.
* **No secret can enter.** A ``RawResponse`` carries the method, host, path and query parameters
  and the body; the adapters never put a header in it, and the bodies are public market data.
* **Bounded.** ``market_data_raw_max_local_gb`` caps the tree. Over the cap the OLDEST artifacts are
  pruned first, but only an artifact whose window is verified (the manifest says what was asked, the
  coverage table says canonical bars for that window are stored) and whose file still matches its
  recorded hash: M4.126 "no automatic destructive cleanup without manifest/canonical verification".
  An artifact that cannot be verified stays, over the cap if need be, and is reported.
* **What is not kept here.** The trade and quote WebSocket journals of M4.62 (30 and 7 days)
  belong to optional tick capture, which M4.127 leaves to later microstructure research (see
  04-07); error bodies are never kept because provider errors are redacted by design (M4.146).
"""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import os
import re
import uuid
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from trading_platform.marketdata import repository as repo
from trading_platform.marketdata.providers.contracts import RawResponse
from trading_platform.marketdata.session_memory import assert_storable

RAW_SUBPATH = ("raw", "market_data")  # under the data root (M4.54)
_SAFE = re.compile(r"^[a-z0-9_]{1,40}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")


class RawKind(StrEnum):
    REST_BARS = "REST_BARS"


class RawArtifactError(Exception):
    """A path or name that is not one this store would ever produce; the message is safe to show."""


@dataclass(frozen=True)
class WrittenArtifact:
    relative_path: str
    content_sha256: str
    raw_bytes: int
    stored_bytes: int
    created: bool  # False when the same answer was already on disk


class RawArtifactStore:
    def __init__(self, root: Path) -> None:
        self._root = root

    @property
    def root(self) -> Path:
        return self._root

    def write(
        self, *, kind: RawKind, provider_id: str, feed_id: str, day: datetime, body: bytes
    ) -> WrittenArtifact:
        assert_storable(provider_id)
        for name, value in (("provider", provider_id), ("feed", feed_id)):
            if not _SAFE.match(value):
                raise RawArtifactError(f"{name} id is not a plain lower-case name")
        digest = hashlib.sha256(body).hexdigest()
        relative = (
            f"{kind.value.lower()}/provider={provider_id}/feed={feed_id}/"
            f"date={day.astimezone(UTC).date().isoformat()}/{digest}.json.gz"
        )
        target = self._root / relative
        compressed = gzip.compress(body, mtime=0)  # mtime 0: the same body is the same bytes
        if target.exists() and target.stat().st_size == len(compressed):
            return WrittenArtifact(relative, digest, len(body), len(compressed), created=False)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f".tmp-{uuid.uuid4().hex}")
        try:
            temp.write_bytes(compressed)
            os.replace(temp, target)  # atomic on one volume
        finally:
            temp.unlink(missing_ok=True)
        return WrittenArtifact(relative, digest, len(body), len(compressed), created=True)

    def path_of(self, relative: str) -> Path:
        """The file for a manifest path, refusing anything that is not inside the tree."""

        target = (self._root / relative).resolve()
        if not target.is_relative_to(self._root.resolve()) or not relative.endswith(".json.gz"):
            raise RawArtifactError("a manifest path points outside the raw tree")
        return target

    def read(self, relative: str) -> bytes:
        return gzip.decompress(self.path_of(relative).read_bytes())

    def matches(self, relative: str, content_sha256: str) -> bool:
        """True only when the file exists, decompresses, and hashes to what the manifest says."""

        if not _SHA.match(content_sha256):
            return False
        try:
            return hashlib.sha256(self.read(relative)).hexdigest() == content_sha256
        except (OSError, EOFError, gzip.BadGzipFile, RawArtifactError):
            return False

    def delete(self, relative: str) -> None:
        self.path_of(relative).unlink(missing_ok=True)

    def size_bytes(self) -> int:
        if not self._root.exists():
            return 0
        return sum(f.stat().st_size for f in self._root.rglob("*") if f.is_file())


# -- writing from a backfill ----------------------------------------------------------------------
RawSink = Callable[[Sequence[RawResponse], Any, tuple[int, int]], Awaitable[None]]
"""``sink(answers, request, window)``: what ``run_backfill`` calls after each chunk."""


def make_raw_sink(
    factory: async_sessionmaker[AsyncSession], root: Path, *, now: datetime
) -> RawSink:
    """A sink that stores each answer and its manifest row. It may raise (a full disk, a lost
    database): ``run_backfill`` turns that into a note on its result and carries on, because a raw
    copy is forensic and the bars are the product."""

    store = RawArtifactStore(root)

    async def sink(answers: Sequence[RawResponse], request: Any, window: tuple[int, int]) -> None:
        for answer in answers:
            written = await asyncio.to_thread(
                store.write,
                kind=RawKind.REST_BARS,
                provider_id=request.provider_id,
                feed_id=request.feed_id,
                day=now,
                body=answer.body,
            )
            async with factory() as session:
                await repo.register_raw_artifact(
                    session,
                    kind=RawKind.REST_BARS.value,
                    provider_id=request.provider_id,
                    feed_id=request.feed_id,
                    instrument_id=request.instrument_id,
                    timeframe_seconds=request.timeframe_seconds,
                    window_start_ns=window[0],
                    window_end_ns=window[1],
                    written=written,
                    request=dict(answer.request),
                    http_status=answer.status,
                    created_at=now,
                )
                await session.commit()

    return sink


# -- retention ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Candidate:
    artifact_id: uuid.UUID
    relative_path: str
    content_sha256: str
    stored_bytes: int
    created_at: datetime
    verified: bool  # canonical bars cover this artifact's window


@dataclass
class PrunePlan:
    total_bytes: int
    cap_bytes: int
    over_cap_bytes: int = 0
    selected: list[Candidate] = field(default_factory=list)
    kept_unverified: list[Candidate] = field(default_factory=list)  # would be pruned, cannot be
    remaining_bytes: int = 0


async def prune_candidates(session: AsyncSession) -> list[Candidate]:
    """Every live artifact with its verification, oldest first. The coverage of a series is read
    once, however many artifacts it has."""

    series_cache: dict[tuple[Any, ...], list[tuple[int, int]]] = {}
    found: list[Candidate] = []
    for artifact in await repo.live_raw_artifacts(session):
        verified = False
        if (
            artifact.instrument_id is not None
            and artifact.timeframe_seconds is not None
            and artifact.window_start_ns is not None
            and artifact.window_end_ns is not None
        ):
            key = (
                artifact.instrument_id,
                artifact.provider_id,
                artifact.feed_id,
                artifact.timeframe_seconds,
            )
            if key not in series_cache:
                series_cache[key] = await repo.coverage_intervals(
                    session,
                    instrument_id=artifact.instrument_id,
                    provider_id=artifact.provider_id,
                    feed_id=artifact.feed_id,
                    data_kind="bars",
                    timeframe_seconds=artifact.timeframe_seconds,
                    adjustment_mode="RAW",
                )
            verified = any(
                start <= artifact.window_start_ns and artifact.window_end_ns <= end
                for start, end in series_cache[key]
            )
        found.append(
            Candidate(
                artifact.artifact_id,
                artifact.relative_path,
                artifact.content_sha256,
                artifact.stored_bytes,
                artifact.created_at,
                verified,
            )
        )
    return found


def plan_prune(candidates: Iterable[Candidate], *, total_bytes: int, cap_bytes: int) -> PrunePlan:
    """Oldest first, verified ones only, until the tree fits the cap. Nothing at all while the tree
    is within the cap: M4.126 keeps REST artifacts "as practical", so age alone never deletes."""

    plan = PrunePlan(total_bytes=total_bytes, cap_bytes=cap_bytes)
    plan.over_cap_bytes = max(0, total_bytes - cap_bytes)
    plan.remaining_bytes = total_bytes
    for candidate in sorted(candidates, key=lambda c: (c.created_at, c.relative_path)):
        if plan.remaining_bytes <= cap_bytes:
            break
        if not candidate.verified:
            plan.kept_unverified.append(candidate)
            continue
        plan.selected.append(candidate)
        plan.remaining_bytes -= candidate.stored_bytes
    return plan


@dataclass
class PruneResult:
    deleted: int = 0
    freed_bytes: int = 0
    skipped_mismatch: list[str] = field(default_factory=list)  # file differs from its manifest


async def execute_prune(
    factory: async_sessionmaker[AsyncSession],
    store: RawArtifactStore,
    plan: PrunePlan,
    *,
    now: datetime,
) -> PruneResult:
    """Delete the planned files whose bytes still hash to the manifest, then mark the rows. The row
    is marked AFTER the file is gone: a crash in between leaves a row for a missing file, which the
    next run marks, never a file nobody knows about."""

    result = PruneResult()
    for candidate in plan.selected:
        ok = await asyncio.to_thread(
            store.matches, candidate.relative_path, candidate.content_sha256
        )
        if not ok:
            result.skipped_mismatch.append(candidate.relative_path)
            continue
        await asyncio.to_thread(store.delete, candidate.relative_path)
        async with factory() as session:
            await repo.mark_raw_artifact_pruned(session, candidate.artifact_id, now=now)
            await session.commit()
        result.deleted += 1
        result.freed_bytes += candidate.stored_bytes
    return result
