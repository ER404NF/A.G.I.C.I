"""Log files that stay small: a file is renamed when full and three old ones are kept."""

from __future__ import annotations

import logging
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

MAX_BYTES = 5 * 1024 * 1024
KEPT = 3


class LineLog:
    """Raw output lines of a child process, written as they come."""

    def __init__(self, path: Path) -> None:
        self._handler = RotatingFileHandler(
            path, maxBytes=MAX_BYTES, backupCount=KEPT, encoding="utf-8", delay=True
        )
        self._lock = threading.Lock()

    def write(self, line: str) -> None:
        record = logging.LogRecord("child", logging.INFO, "", 0, line.rstrip("\r\n"), None, None)
        with self._lock:
            self._handler.handle(record)

    def close(self) -> None:
        self._handler.close()


def rotate_when_full(path: Path) -> None:
    """For a file other programs append to: called while none of them runs."""

    try:
        if path.stat().st_size > MAX_BYTES:
            path.replace(path.with_name(f"{path.name}.1"))
    except OSError:
        return  # missing, or still open somewhere: it is only a log


def configure_launcher_log(path: Path) -> None:
    handler = RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=KEPT, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
    root = logging.getLogger("agici_desktop")
    for old in list(root.handlers):
        root.removeHandler(old)
        old.close()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    root.propagate = False
