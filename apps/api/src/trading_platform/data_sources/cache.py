"""M0.38 response cache: bytes on local disk, keyed by URL, verified on every read.

Source: spec/milestones/M00.md M0.38 ("SEC filing documents: cache indefinitely"; "Company Facts:
refresh because new filings add facts"). A cached response is a file pair under the cache root:

    <root>/<ab>/<sha256-of-url>.body    the bytes exactly as received
    <root>/<ab>/<sha256-of-url>.json    url, fetched_at, body sha256, size, content type

Rules this module enforces and nothing else decides for it:

* **Immutable or fresh.** ``max_age=None`` is "keep indefinitely" (an accession's own documents
  never change); a duration is a time-to-live after which the entry is a miss, never stale.
* **Verified.** The body hash in the sidecar is checked on each read; a file that was edited,
  truncated or half-written is a miss (and is replaced by the next fetch), never served.
* **Atomic.** A body is written to a temporary name and renamed, the sidecar last, so a crash leaves
  either the old entry or no entry, and a reader never sees a body without its sidecar.
* **Only what was requested.** The key is the URL; the cache never stores request headers, so no
  User-Agent contact address ends up on disk.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path


@dataclass(frozen=True)
class CachedResponse:
    url: str
    body: bytes
    fetched_at: datetime
    content_type: str | None


class FileResponseCache:
    def __init__(
        self, root: Path, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._root = root
        self._now = now

    # -- paths -----------------------------------------------------------------------------------
    @staticmethod
    def key(url: str) -> str:
        return hashlib.sha256(url.encode("utf-8")).hexdigest()

    def _paths(self, url: str) -> tuple[Path, Path]:
        digest = self.key(url)
        folder = self._root / digest[:2]
        return folder / f"{digest}.body", folder / f"{digest}.json"

    # -- reading ---------------------------------------------------------------------------------
    def get(self, url: str, *, max_age: timedelta | None) -> CachedResponse | None:
        body_path, meta_path = self._paths(url)
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            body = body_path.read_bytes()
            fetched_at = datetime.fromisoformat(meta["fetched_at"])
            if meta["url"] != url or meta["sha256"] != hashlib.sha256(body).hexdigest():
                return None
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if fetched_at.tzinfo is None:
            return None
        if max_age is not None and self._now() - fetched_at >= max_age:
            return None
        return CachedResponse(
            url=url, body=body, fetched_at=fetched_at, content_type=meta.get("content_type")
        )

    # -- writing ---------------------------------------------------------------------------------
    def put(self, url: str, body: bytes, *, content_type: str | None = None) -> None:
        body_path, meta_path = self._paths(url)
        body_path.parent.mkdir(parents=True, exist_ok=True)
        meta = {
            "url": url,
            "fetched_at": self._now().astimezone(UTC).isoformat(),
            "sha256": hashlib.sha256(body).hexdigest(),
            "size": len(body),
            "content_type": content_type,
        }
        self._atomic(body_path, body)
        self._atomic(meta_path, json.dumps(meta, sort_keys=True).encode("utf-8"))

    @staticmethod
    def _atomic(path: Path, data: bytes) -> None:
        temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            temporary.write_bytes(data)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def delete(self, url: str) -> None:
        for path in self._paths(url):
            path.unlink(missing_ok=True)
