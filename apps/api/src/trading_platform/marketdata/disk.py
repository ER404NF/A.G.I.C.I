"""Local disk budget for the market-data store (M4.145).

The spec asks for a "local disk cap warning at 85%" and for "background backfill [to pause]
before disk exhaustion", and its example config shows ``storage.max_local_gb: 50`` while stating
that exact local resource thresholds are configurable. So the cap is an APP-LEVEL quota on the
Parquet tree (``Settings.market_data_max_local_gb``, default 50 from that example), not the raw
filesystem capacity: usage is the summed size of the files under the store root.

* 85% of the cap: ``WARNING`` (``market-data doctor`` shows it);
* 100% of the cap: ``FULL`` - a backfill stops BEFORE the next provider request instead of
  writing past the budget, and says so in its result. 100% is this build's reading of "before
  exhaustion" (the spec gives no second number); the 15% headroom between warning and pause is
  what lets an operator act before anything stops.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

WARN_FRACTION = 0.85  # M4.145
PAUSE_FRACTION = 1.0
_GIB = 1024**3


class DiskLevel(StrEnum):
    OK = "OK"
    WARNING = "WARNING"
    FULL = "FULL"


@dataclass(frozen=True)
class DiskReport:
    used_bytes: int
    cap_bytes: int

    @property
    def fraction(self) -> float:
        return self.used_bytes / self.cap_bytes

    @property
    def level(self) -> DiskLevel:
        if self.fraction >= PAUSE_FRACTION:
            return DiskLevel.FULL
        if self.fraction >= WARN_FRACTION:
            return DiskLevel.WARNING
        return DiskLevel.OK

    def describe(self) -> str:
        return (
            f"{self.used_bytes / _GIB:.2f} GiB of {self.cap_bytes / _GIB:.0f} GiB cap "
            f"({self.fraction:.1%})"
        )


def directory_size_bytes(root: Path) -> int:
    """Total size of every regular file under ``root`` (0 when it does not exist yet). A file
    that vanishes mid-walk (a compaction or temp-file cleanup) is simply not counted."""

    total = 0
    pending = [root]
    while pending:
        current = pending.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def disk_report(root: Path, max_local_gb: int) -> DiskReport:
    if max_local_gb <= 0:
        raise ValueError("max_local_gb must be positive")
    return DiskReport(directory_size_bytes(root), max_local_gb * _GIB)


def backfill_pause_reason(root: Path, max_local_gb: int) -> str | None:
    """None while a backfill may continue; otherwise the plain-language reason it must stop."""

    report = disk_report(root, max_local_gb)
    if report.level is DiskLevel.FULL:
        return (
            f"market-data store is at its local disk cap: {report.describe()}; "
            "raise MARKET_DATA_MAX_LOCAL_GB or free space, then run the backfill again"
        )
    return None
