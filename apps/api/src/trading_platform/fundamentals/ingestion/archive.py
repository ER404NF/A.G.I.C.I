"""Reading the SEC bulk ZIPs safely (M8.11, M8.93; security tests M8.106 #104-106).

``submissions.zip`` and ``companyfacts.zip`` are public files, but a ZIP is still input from outside
the process: it can claim a tiny size and inflate to gigabytes, carry names that try to climb out of
a directory, or simply be huge. This module never extracts anything to disk. It indexes the archive
against an allowlist of the published member names, reads one member at a time into memory, and
refuses a member before or while reading it when it breaks a limit:

* name not on the allowlist (a path, a traversal, a drive letter, an unknown file): ignored and
  counted; it is never opened, and no name is ever used to build a filesystem path
* a name that appears twice: refused, because which copy "wins" depends on the reader
* encrypted member, or a corrupt one (bad CRC / bad stream)
* declared decompressed size over the per-artifact cap (M8.93: 100 MB for JSON)
* expansion ratio over the guard (declared size against compressed size), for members big enough
  for the ratio to mean anything
* running total of bytes read over the run's cap

Every limit is configurable (M8.93: "make configurable and log rejections"). The defaults other than
the 100 MB per-artifact cap are project choices, not figures the spec states: the ratio guard of 200
sits far above what JSON compresses to (tens to one) and far below a bomb (hundreds to thousands to
one), and the 8 GiB total is a ceiling for one run, to be raised on purpose for a full bootstrap.
"""

from __future__ import annotations

import logging
import re
import zipfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import TracebackType

logger = logging.getLogger(__name__)

# M8.93, as stated by the spec
DEFAULT_MAX_MEMBER_BYTES = 100 * 1024 * 1024
# project choices (see the module docstring)
DEFAULT_MAX_TOTAL_BYTES = 8 * 1024 * 1024 * 1024
DEFAULT_MAX_RATIO = 200
DEFAULT_RATIO_FLOOR_BYTES = 1024 * 1024  # below this the ratio says nothing and is not checked

_MAIN = re.compile(r"^CIK(\d{10})\.json$")
_SHARD = re.compile(r"^CIK(\d{10})-submissions-(\d{3})\.json$")
_ENCRYPTED_FLAG = 0x1


class RejectionReason(StrEnum):
    NOT_A_ZIP = "NOT_A_ZIP"
    UNSAFE_NAME = "UNSAFE_NAME"
    DUPLICATE_NAME = "DUPLICATE_NAME"
    ENCRYPTED = "ENCRYPTED"
    TOO_LARGE = "TOO_LARGE"
    EXPANSION_RATIO = "EXPANSION_RATIO"
    TOTAL_CAP = "TOTAL_CAP"
    CORRUPT = "CORRUPT"
    NOT_FOUND = "NOT_FOUND"


class ArchiveRejected(Exception):
    def __init__(self, reason: RejectionReason, member: str, detail: str) -> None:
        super().__init__(f"{reason.value}: {member!r}: {detail}")
        self.reason = reason
        self.member = member
        self.detail = detail


@dataclass(frozen=True)
class ArchiveLimits:
    max_member_bytes: int = DEFAULT_MAX_MEMBER_BYTES
    max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES
    max_ratio: int = DEFAULT_MAX_RATIO
    ratio_floor_bytes: int = DEFAULT_RATIO_FLOOR_BYTES

    def __post_init__(self) -> None:
        if min(self.max_member_bytes, self.max_total_bytes, self.max_ratio) <= 0:
            raise ValueError("archive limits must be positive")
        if self.ratio_floor_bytes < 0:
            raise ValueError("the ratio floor cannot be negative")


def _looks_unsafe(name: str) -> bool:
    """A name that tries to be a path rather than a plain file name."""

    return (
        "\x00" in name
        or ".." in name
        or name.startswith(("/", "\\"))
        or "/" in name.rstrip("/")
        or "\\" in name
        or re.match(r"^[A-Za-z]:", name) is not None
    )


class BulkArchive:
    """One SEC bulk ZIP, opened for reading. Use as a context manager."""

    def __init__(self, path: Path | str, limits: ArchiveLimits | None = None) -> None:
        self.path = Path(path)
        self.limits = limits or ArchiveLimits()
        self.bytes_read = 0
        self.rejections: list[tuple[str, RejectionReason, str]] = []
        self.ignored: int = 0  # members that are not SEC CIK files (directories included)
        self._infos: dict[str, zipfile.ZipInfo] = {}
        self._poisoned: set[str] = set()
        try:
            self._zip = zipfile.ZipFile(self.path)
        except (zipfile.BadZipFile, OSError) as exc:
            raise ArchiveRejected(RejectionReason.NOT_A_ZIP, self.path.name, str(exc)) from exc
        self._index()

    def __enter__(self) -> BulkArchive:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._zip.close()

    # -- indexing --------------------------------------------------------------------------
    def _reject(self, member: str, reason: RejectionReason, detail: str) -> ArchiveRejected:
        # the member name is attacker-controlled text: it is logged as data, repr-quoted
        logger.warning(
            "fundamentals.archive.rejected archive=%s member=%r reason=%s detail=%s",
            self.path.name,
            member,
            reason.value,
            detail,
        )
        self.rejections.append((member, reason, detail))
        return ArchiveRejected(reason, member, detail)

    def _index(self) -> None:
        for info in self._zip.infolist():
            name = info.filename
            if info.is_dir():
                self.ignored += 1
                continue
            if _MAIN.match(name) or _SHARD.match(name):
                if name in self._infos or name in self._poisoned:
                    self._infos.pop(name, None)
                    self._poisoned.add(name)
                    self._reject(name, RejectionReason.DUPLICATE_NAME, "listed more than once")
                    continue
                self._infos[name] = info
            elif _looks_unsafe(name):
                self._reject(name, RejectionReason.UNSAFE_NAME, "not a plain file name")
            else:
                self.ignored += 1

    # -- what is inside --------------------------------------------------------------------
    def ciks(self) -> list[str]:
        found: set[str] = set()
        for name in self._infos:
            match = _MAIN.match(name) or _SHARD.match(name)
            if match:
                found.add(match.group(1))
        return sorted(found)

    def main_member(self, cik: str) -> str | None:
        name = f"CIK{cik}.json"
        return name if name in self._infos else None

    def shard_members(self, cik: str) -> list[str]:
        """The extra history files of one CIK, in their published order."""

        prefix = f"CIK{cik}-submissions-"
        return sorted(n for n in self._infos if n.startswith(prefix) and _SHARD.match(n))

    # -- reading ---------------------------------------------------------------------------
    def read(self, name: str) -> bytes:
        info = self._infos.get(name)
        if info is None:
            raise self._reject(name, RejectionReason.NOT_FOUND, "not a usable member")
        if info.flag_bits & _ENCRYPTED_FLAG:
            raise self._reject(name, RejectionReason.ENCRYPTED, "encrypted members are not read")
        limits = self.limits
        if info.file_size > limits.max_member_bytes:
            raise self._reject(
                name,
                RejectionReason.TOO_LARGE,
                f"declares {info.file_size} bytes, over the {limits.max_member_bytes} cap",
            )
        if info.file_size > limits.ratio_floor_bytes and info.file_size > limits.max_ratio * max(
            info.compress_size, 1
        ):
            raise self._reject(
                name,
                RejectionReason.EXPANSION_RATIO,
                f"{info.file_size} bytes from {info.compress_size} compressed "
                f"is over a ratio of {limits.max_ratio}",
            )
        if self.bytes_read + info.file_size > limits.max_total_bytes:
            raise self._reject(
                name,
                RejectionReason.TOTAL_CAP,
                f"would take the run past {limits.max_total_bytes} bytes read",
            )
        try:
            with self._zip.open(info) as handle:
                # bounded whatever the header claims: one byte past the cap proves a lie
                data = handle.read(limits.max_member_bytes + 1)
        except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, NotImplementedError) as exc:
            raise self._reject(name, RejectionReason.CORRUPT, str(exc)) from exc
        if len(data) > limits.max_member_bytes:
            raise self._reject(name, RejectionReason.TOO_LARGE, "inflated past the cap")
        self.bytes_read += len(data)
        return data
