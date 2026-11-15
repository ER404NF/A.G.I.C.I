"""The permissions a tool can require of the person the assistant acts for (M10.13).

There is one user today (the owner), so the owner holds every one of these; the names exist so that
a tool says what kind of data it reads and a future second user (or a read-only demo user) can be
given less without touching a tool. A tool is refused when the user lacks a permission it names,
before it runs (ADR-0052).
"""

from __future__ import annotations

NEWS_READ = "news.read"
CALENDAR_READ = "calendar.read"
MARKET_DATA_READ = "market_data.read"
FILINGS_READ = "filings.read"
FUNDAMENTALS_READ = "fundamentals.read"
INSTRUMENTS_READ = "instruments.read"
WORKSPACE_READ = "workspace.read"

OWNER_PERMISSIONS = frozenset(
    {
        NEWS_READ,
        CALENDAR_READ,
        MARKET_DATA_READ,
        FILINGS_READ,
        FUNDAMENTALS_READ,
        INSTRUMENTS_READ,
        WORKSPACE_READ,
    }
)
