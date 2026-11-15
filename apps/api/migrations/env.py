"""Alembic environment (M1.7.4).

Source: spec/milestones/M01.md, M1.7.4 (Migration source of truth).

The database URL comes from ``Settings.database.dsn`` (M1.6.1) — never
duplicated into ``alembic.ini`` — so there is exactly one place a
connection string is assembled from. Uses the async engine/psycopg
dialect already established in ``db/engine.py`` (M1.7.2), following
Alembic's own async-template pattern (``connection.run_sync(...)``)
since the target engine is an ``AsyncEngine``.
"""

import asyncio
import sys
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from trading_platform.core.config import get_settings
from trading_platform.db.base import Base

# Importing this populates Base.metadata with every table (M1.7.5) —
# required before `target_metadata` below is captured.
from trading_platform.db.models import AuditEvent, AuthSession, Job, User  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_url() -> str:
    return get_settings().database.dsn


def run_migrations_offline() -> None:
    """Emit SQL to stdout without a live database connection.

    Used via ``alembic upgrade head --sql`` — genuinely testable in
    this environment even without PostgreSQL installed.
    """

    context.configure(
        url=get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    configuration = config.get_section(config.config_ini_section) or {}
    configuration["sqlalchemy.url"] = get_url()
    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(_do_run_migrations)

    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    if sys.platform == "win32":
        # Same issue `cli.py`'s `main()` guards against: psycopg's
        # async mode cannot run on the `ProactorEventLoop` asyncio.run()
        # uses by default on Windows. `cli.py`'s policy fix never
        # applies here because Alembic is invoked directly (`alembic
        # upgrade head`), not through `trading_platform.cli.main()` —
        # confirmed by actually running this against a live PostgreSQL
        # on Windows, not assumed.
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run_migrations_online())
