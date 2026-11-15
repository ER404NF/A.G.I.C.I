"""Immutable raw artifact store (M8.12).

Every fetched payload is written here BEFORE it is parsed, addressed by its SHA-256, so a parser bug
is fixed by reprocessing stored bytes rather than by hitting the regulator again. Storing the same
bytes twice keeps one file; each fetch still gets its own artifact record (its own retrieval time
and URL). Reads re-hash the file, so silent corruption is detected instead of parsed.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from pathlib import Path

DEFAULT_MAX_BYTES = 512 * 1024 * 1024
_ARTIFACT_NAMESPACE = uuid.UUID("0d9e3c58-7d06-4f52-a3b7-51c1e9a4b3d2")


class ParserStatus(StrEnum):
    PENDING = "PENDING"
    PARSED = "PARSED"
    FAILED = "FAILED"


class RawStoreError(Exception):
    """Base class for raw-store failures."""


class ArtifactTooLargeError(RawStoreError):
    pass


class ArtifactCorruptError(RawStoreError):
    """The stored bytes no longer hash to the recorded digest."""


@dataclass(frozen=True)
class RawArtifact:
    artifact_id: uuid.UUID
    source: str
    source_url: str
    retrieved_at: datetime
    http_status: int
    content_type: str | None
    sha256: str
    byte_length: int
    storage_path: str  # relative to the store root, forward slashes
    parser_status: ParserStatus = ParserStatus.PENDING

    def with_status(self, status: ParserStatus) -> RawArtifact:
        return replace(self, parser_status=status)


class RawArtifactStore:
    def __init__(self, root: Path, *, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        self._root = root
        self._max_bytes = max_bytes

    @staticmethod
    def _relative_path(digest: str) -> str:
        return f"sha256/{digest[:2]}/{digest[2:4]}/{digest}.bin"

    def _absolute(self, relative: str) -> Path:
        path = (self._root / relative).resolve()
        if self._root.resolve() not in path.parents:
            raise RawStoreError("the storage path escapes the store root")
        return path

    def put(
        self,
        content: bytes,
        *,
        source: str,
        source_url: str,
        retrieved_at: datetime,
        http_status: int,
        content_type: str | None = None,
    ) -> RawArtifact:
        if retrieved_at.tzinfo is None:
            raise RawStoreError("retrieved_at must be timezone-aware")
        if len(content) > self._max_bytes:
            raise ArtifactTooLargeError(
                f"{len(content)} bytes exceeds the {self._max_bytes} byte limit"
            )
        digest = hashlib.sha256(content).hexdigest()
        relative = self._relative_path(digest)
        path = self._absolute(relative)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
            try:
                temporary.write_bytes(content)
                os.replace(temporary, path)  # atomic: a reader never sees a partial file
            finally:
                temporary.unlink(missing_ok=True)
        return RawArtifact(
            artifact_id=uuid.uuid5(
                _ARTIFACT_NAMESPACE, f"{digest}|{source_url}|{retrieved_at.isoformat()}"
            ),
            source=source,
            source_url=source_url,
            retrieved_at=retrieved_at,
            http_status=http_status,
            content_type=content_type,
            sha256=digest,
            byte_length=len(content),
            storage_path=relative,
        )

    def read(self, artifact: RawArtifact) -> bytes:
        path = self._absolute(artifact.storage_path)
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != artifact.sha256:
            raise ArtifactCorruptError(f"{artifact.storage_path} no longer matches its SHA-256")
        return content

    def exists(self, sha256: str) -> bool:
        return self._absolute(self._relative_path(sha256)).exists()
