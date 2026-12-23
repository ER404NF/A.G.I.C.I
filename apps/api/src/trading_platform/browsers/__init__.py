"""The seam for agent browsers: one browser per agent task, kept apart from the owner's own.

No browser engine is connected yet. ``BrowserPort`` is the one place a future engine (for example
a per-profile browser manager) plugs in, and ``BrowserPool`` enforces how many may be open at once
on this computer. With the default ``NoBrowserEngine`` nothing can be opened, and the status route
says so. The agent never sees credentials: a port opens a browser, it does not hold secrets.
"""

from trading_platform.browsers.pool import BrowserLimitReached, BrowserPool
from trading_platform.browsers.port import (
    BrowserHandle,
    BrowserPort,
    BrowserUnavailable,
    NoBrowserEngine,
)

__all__ = [
    "BrowserHandle",
    "BrowserLimitReached",
    "BrowserPool",
    "BrowserPort",
    "BrowserUnavailable",
    "NoBrowserEngine",
]
