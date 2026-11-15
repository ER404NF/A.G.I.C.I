"""Shared fixtures for integration tests that need a real PostgreSQL.

``factory`` gives each test its own throwaway schema (``search_path``) with
the real ORM tables created in it, dropped afterwards, so nothing touches
real application data. It **skips** (never fails) when no usable settings
or database exist, keeping the suite DB-free by default.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import trading_platform.db.models  # noqa: F401  (registers every table, so one file runs alone)
from trading_platform.core.config import Settings
from trading_platform.db.base import Base

Factory = async_sessionmaker[AsyncSession]


@pytest.fixture
async def factory() -> AsyncIterator[Factory]:
    try:
        settings = Settings()
    except Exception:
        pytest.skip("no usable settings/secrets for a real PostgreSQL")

    schema = f"t_{uuid.uuid4().hex[:12]}"
    admin = create_async_engine(settings.database.dsn)
    try:
        async with asyncio.timeout(5):
            async with admin.begin() as connection:
                # pg_trgm/unaccent are database-wide; `public` stays on the search_path
                # below so their operator classes resolve inside the throwaway schema.
                await connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
                await connection.execute(text("CREATE EXTENSION IF NOT EXISTS unaccent"))
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        await admin.dispose()
        pytest.skip(f"PostgreSQL not reachable/usable: {type(exc).__name__}")

    engine = create_async_engine(
        settings.database.dsn, connect_args={"options": f"-c search_path={schema},public"}
    )
    try:
        async with engine.begin() as connection:
            # checkfirst=False: `public` is on the search_path, so a migrated dev database's
            # tables there would otherwise be seen as "already existing".
            await connection.run_sync(lambda c: Base.metadata.create_all(c, checkfirst=False))
        yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    finally:
        await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()
