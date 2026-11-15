"""Async SQLAlchemy engine construction (M1.7.2/M1.7.3).

Source: spec/milestones/M01.md, M1.7.2 (SQLAlchemy 2.0 + psycopg 3,
async API for web request paths) and M1.7.3 (``db/engine.py``
contract: ``create_database_engine(settings) -> AsyncEngine``).

Wired into ``main.py``'s lifespan (one engine per process, stored on
``app.state.db_engine``, disposed at shutdown) and used by
``health/router.py``'s readiness check. Safe to wire even without a
reachable PostgreSQL (Docker isn't installed in this development
environment — see ``compose.yaml``'s own "NOT VERIFIED" note) because
``create_async_engine`` is lazy — it never opens a connection until
first use, confirmed by running the full app/test suite with this
wired in. This module is unit tested for correct *construction* (URL,
driver, pooling) without ever opening a connection.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from trading_platform.core.config import Settings


def create_database_engine(settings: Settings) -> AsyncEngine:
    """One engine per process. ``postgresql+psycopg`` is psycopg 3's
    dialect name; it supports async natively, so the same DSN that
    builds a sync engine elsewhere works here via
    ``create_async_engine`` (M1.7.2). ``pool_pre_ping`` avoids handing
    out a connection PostgreSQL has since dropped (idle timeout,
    restart) — a standard, non-speculative production default.
    """

    return create_async_engine(settings.database.dsn, pool_pre_ping=True)
