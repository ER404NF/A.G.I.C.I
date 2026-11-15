"""Source-adapter interface + raw snapshot storage (M3.7.1, M3.19, M3.5.8).

Pipeline (M3.7.1)::

    HTTP/manual acquisition -> raw bytes persisted append-only
      -> SHA-256 + manifest -> validation -> parser -> staging rows -> ...

Raw bytes are stored BEFORE anything interprets them, append-only: a stored file
is never overwritten or rewritten. If the same relative name already exists with
different content, the new file gets a content-hash suffix instead. A database
transaction is never held open across a download (M3.7.1) — callers fetch first,
then open a short transaction to record the snapshot.

Filesystem convention (M3.5.8)::

    <data_root>/raw/instrument_master/<source_id>/<YYYY>/<MM>/<DD>/<filename>
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

RAW_SUBDIR = Path("raw") / "instrument_master"


@dataclass(frozen=True)
class RawSnapshot:
    """One retrieved (or manually imported) file, before interpretation."""

    source_id: str
    source_uri: str
    content: bytes
    retrieved_at: datetime
    filename: str
    http_etag: str | None = None
    http_last_modified: str | None = None
    source_created_at: datetime | None = None
    effective_date: str | None = None

    def __post_init__(self) -> None:
        if self.retrieved_at.tzinfo is None:
            raise ValueError("retrieved_at must be timezone-aware (M1.16.2 UTC storage)")
        if "/" in self.filename or "\\" in self.filename or self.filename in {"", ".", ".."}:
            raise ValueError(f"unsafe snapshot filename: {self.filename!r}")

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()


@dataclass(frozen=True)
class StoredSnapshot:
    source_id: str
    source_uri: str
    retrieved_at: datetime
    content_sha256: str
    byte_length: int
    storage_path: str  # relative to data_root, forward slashes
    manifest_path: str
    http_etag: str | None
    http_last_modified: str | None
    source_created_at: datetime | None
    effective_date: str | None


@dataclass(frozen=True)
class FetchContext:
    """What a fetch may use. ``previous_etag``/``previous_last_modified`` enable
    conditional requests (M3.7.2)."""

    now: datetime
    previous_etag: str | None = None
    previous_last_modified: str | None = None


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceInstrumentRecord:
    """A parsed row in the neutral staging shape (M3.5.9). Never canonical."""

    source_id: str
    source_key: str
    raw_record: Mapping[str, Any]
    parsed_symbol: str | None = None
    parsed_name: str | None = None
    parsed_type: str | None = None
    parsed_exchange: str | None = None
    parsed_status: str | None = None
    parser_warnings: tuple[str, ...] = field(default_factory=tuple)


class InstrumentMasterSource(Protocol):
    """M3.19. Manual sources implement ``fetch`` as "unsupported" and provide only
    ``validate`` and ``parse`` (a saved HTML page or normalized CSV)."""

    source_id: str
    parser_id: str
    parser_version: str

    async def fetch(self, ctx: FetchContext) -> RawSnapshot: ...

    def validate(self, snapshot: RawSnapshot) -> ValidationResult: ...

    def parse(self, snapshot: RawSnapshot) -> Iterable[SourceInstrumentRecord]: ...


class FetchUnsupportedError(RuntimeError):
    """Raised by manual-only sources (e.g. KAP): use the manual import command."""


class SnapshotStore:
    """Append-only raw-file store rooted at ``data_root`` (M3.5.8)."""

    def __init__(self, data_root: Path) -> None:
        self._root = data_root

    def store(self, snapshot: RawSnapshot) -> StoredSnapshot:
        sha = snapshot.sha256
        when = snapshot.retrieved_at.astimezone(UTC)
        directory = RAW_SUBDIR / snapshot.source_id / f"{when:%Y}" / f"{when:%m}" / f"{when:%d}"
        target_dir = self._root / directory
        target_dir.mkdir(parents=True, exist_ok=True)

        target = target_dir / snapshot.filename
        if target.exists():
            if hashlib.sha256(target.read_bytes()).hexdigest() == sha:
                pass  # identical bytes already stored: reuse, never rewrite
            else:
                stem, dot, suffix = snapshot.filename.rpartition(".")
                name = f"{stem}-{sha[:8]}.{suffix}" if dot else f"{snapshot.filename}-{sha[:8]}"
                target = target_dir / name
                # even the suffixed name must not clobber differing content
                if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() != sha:
                    raise FileExistsError(f"refusing to overwrite {target}")
        if not target.exists():
            with target.open("xb") as handle:  # exclusive create: append-only
                handle.write(snapshot.content)

        manifest = target.with_name(target.name + ".manifest.json")
        stored = StoredSnapshot(
            source_id=snapshot.source_id,
            source_uri=snapshot.source_uri,
            retrieved_at=snapshot.retrieved_at,
            content_sha256=sha,
            byte_length=len(snapshot.content),
            storage_path=(directory / target.name).as_posix(),
            manifest_path=(directory / manifest.name).as_posix(),
            http_etag=snapshot.http_etag,
            http_last_modified=snapshot.http_last_modified,
            source_created_at=snapshot.source_created_at,
            effective_date=snapshot.effective_date,
        )
        if not manifest.exists():
            with manifest.open("x", encoding="utf-8") as handle:
                json.dump(_manifest_dict(stored), handle, indent=2, sort_keys=True)
        return stored

    def read(self, storage_path: str) -> bytes:
        return (self._root / storage_path).read_bytes()

    def verify(self, storage_path: str, expected_sha256: str) -> bool:
        """True when the stored file still hashes to ``expected_sha256`` (tamper /
        bit-rot check for rebuilds, M3.10)."""

        path = self._root / storage_path
        return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected_sha256


def _manifest_dict(stored: StoredSnapshot) -> dict[str, Any]:
    return {
        "source_id": stored.source_id,
        "source_uri": stored.source_uri,
        "retrieved_at": stored.retrieved_at.isoformat(),
        "content_sha256": stored.content_sha256,
        "byte_length": stored.byte_length,
        "storage_path": stored.storage_path,
        "http_etag": stored.http_etag,
        "http_last_modified": stored.http_last_modified,
        "source_created_at": stored.source_created_at.isoformat()
        if stored.source_created_at
        else None,
        "effective_date": stored.effective_date,
    }
