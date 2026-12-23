"""Compare the database's applied Alembic revision to the code's head
(M1.21 readiness ``migrations`` check, M1.48 ``doctor`` "Migration head").

One implementation shared by ``cli.py`` (which builds a throwaway
engine) and ``health/router.py`` (which reuses the process-wide one).
"""

from __future__ import annotations

import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from trading_platform.core.config import migrations_dir


def read_script_head() -> str | None:
    """The head revision declared by the migration scripts on disk."""

    from alembic.script import ScriptDirectory

    return ScriptDirectory(str(migrations_dir())).get_current_head()


async def check_migration_head(engine: AsyncEngine, *, timeout_seconds: float) -> tuple[bool, str]:
    """``(True, "")`` when the database is at the scripts' head, else
    ``(False, reason)``. Connection failures and timeouts are reported
    as ``(False, reason)`` too — never raised — since both callers
    treat "cannot tell" as "not ready"."""

    # Blocking filesystem reads (ASYNC240) — off the event loop.
    script_head = await asyncio.to_thread(read_script_head)

    async def _query() -> str | None:
        async with engine.connect() as connection:
            result = await connection.execute(text("SELECT version_num FROM alembic_version"))
            row = result.first()
            return row[0] if row else None

    try:
        db_version = await asyncio.wait_for(_query(), timeout=timeout_seconds)
    except TimeoutError:
        return False, f"timed out after {timeout_seconds:.0f}s"
    except Exception as exc:
        return False, str(exc).splitlines()[0]

    if db_version == script_head:
        return True, ""
    if db_version is None:
        return False, f"database has no migrations applied (script head: {script_head})"
    return False, f"database at {db_version}, script head is {script_head}"
