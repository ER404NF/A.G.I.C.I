"""FastAPI routes for liveness/readiness (M1.21).

Source: spec/milestones/M01.md, M1.21 (Health and readiness). Wraps the
FastAPI-free checks in ``health/service.py``.

``database_check`` and ``migration_check`` are wired to real probes
against ``request.app.state.db_engine`` (M1.7.3's engine, created once
at startup in ``main.py``'s lifespan): a ``SELECT 1`` reachability probe
and a comparison of the database's ``alembic_version`` row with the
migration scripts' head (``db/migration_status.py``, shared with
``cli.py``'s ``doctor``). Readiness is ``ok`` only when both pass, so
``GET /health/ready`` is 503 against an unreachable or un-migrated
database and 200 against a migrated one (verified live).
"""

from __future__ import annotations

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from trading_platform.core.config import Settings, get_settings
from trading_platform.db.migration_status import check_migration_head
from trading_platform.health.service import (
    CheckResult,
    CheckStatus,
    DependencyCheck,
    check_liveness,
    check_readiness,
)

router = APIRouter()

# Deliberately much shorter than cli.py's interactive 5s `doctor`/
# `db-check` timeout: this check can run on every readiness poll (a
# load balancer or orchestrator hitting it repeatedly), not once at a
# human's request, so it must fail fast rather than block each poll
# for seconds.
_READINESS_DB_TIMEOUT_SECONDS = 2.0


def _make_database_check(engine: AsyncEngine) -> DependencyCheck:
    """Same probe shape as ``cli.py``'s already-proven
    ``_check_database_reachable`` (``SELECT 1`` through a fresh
    connection, timeout-guarded so a silently-dropped connection
    attempt can't hang readiness forever) — reused here as a bound
    closure instead of a fresh engine per call, since this engine is
    long-lived (one per process, M1.7.3) rather than created and
    disposed per check."""

    async def _check() -> CheckResult:
        async def _probe() -> None:
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))

        try:
            await asyncio.wait_for(_probe(), timeout=_READINESS_DB_TIMEOUT_SECONDS)
            return CheckResult(status=CheckStatus.OK)
        except TimeoutError:
            return CheckResult(
                status=CheckStatus.ERROR,
                detail=f"timed out after {_READINESS_DB_TIMEOUT_SECONDS:.0f}s",
            )
        except Exception as exc:  # pragma: no cover - exact driver error varies
            return CheckResult(status=CheckStatus.ERROR, detail=str(exc).splitlines()[0])

    return _check


def _make_migration_check(engine: AsyncEngine) -> DependencyCheck:
    """M1.21's mandatory ``migrations`` readiness check: the database's
    applied Alembic revision must equal the code's head. Same short
    timeout as the database probe."""

    async def _check() -> CheckResult:
        ok, detail = await check_migration_head(
            engine, timeout_seconds=_READINESS_DB_TIMEOUT_SECONDS
        )
        return CheckResult(
            status=CheckStatus.OK if ok else CheckStatus.ERROR, detail=detail or None
        )

    return _check


def get_migration_check(request: Request) -> DependencyCheck | None:
    """Overridable in tests exactly like ``get_database_check``."""

    engine = getattr(request.app.state, "db_engine", None)
    if engine is None:  # pragma: no cover - always set once main.py's lifespan runs
        return None
    return _make_migration_check(engine)


def get_database_check(request: Request) -> DependencyCheck | None:
    """A real FastAPI dependency (not a bare function call) so tests
    can override it via ``app.dependency_overrides`` — the same
    pattern this app already uses for ``get_settings`` — instead of
    needing a live database, or a fake engine wired all the way
    through ``app.state``, just to exercise ``check_readiness``'s
    aggregation logic."""

    engine = getattr(request.app.state, "db_engine", None)
    if engine is None:  # pragma: no cover - always set once main.py's lifespan runs
        return None
    return _make_database_check(engine)


@router.get("/health/live")
def liveness() -> dict[str, str]:
    return {"status": check_liveness().status.value}


@router.get("/health/ready")
async def readiness(
    response: Response,
    settings: Annotated[Settings, Depends(get_settings)],
    database_check: Annotated[DependencyCheck | None, Depends(get_database_check)],
    migration_check: Annotated[DependencyCheck | None, Depends(get_migration_check)],
) -> dict[str, object]:
    result = await check_readiness(
        settings, database_check=database_check, migration_check=migration_check
    )
    if not result.is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": result.status.value,
        "checks": {name: check.value for name, check in result.checks.items()},
    }
