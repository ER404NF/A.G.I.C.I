"""What an agent-browser engine must be able to do. Nothing else is assumed about any engine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class BrowserUnavailable(Exception):  # noqa: N818 - reads better than BrowserUnavailableError
    """No browser engine is connected, or it could not open one."""


@dataclass(frozen=True)
class BrowserHandle:
    browser_id: str
    label: str


class BrowserPort(Protocol):
    name: str

    async def available(self) -> bool:
        """Whether an engine is connected and ready right now."""
        ...

    async def open(self, label: str) -> BrowserHandle:
        """Open one separate browser. Raises ``BrowserUnavailable`` when it cannot."""
        ...

    async def close(self, browser_id: str) -> None:
        """Close it. Closing one that is already gone is not an error."""
        ...


class NoBrowserEngine:
    """The default: no engine is connected, so nothing can be opened."""

    name = "none"

    async def available(self) -> bool:
        return False

    async def open(self, label: str) -> BrowserHandle:
        raise BrowserUnavailable("no browser engine is connected yet")

    async def close(self, browser_id: str) -> None:
        return None
