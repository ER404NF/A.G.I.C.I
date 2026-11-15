"""Health and readiness check logic (M1.21).

Source: spec/milestones/M01.md, M1.21 (Health and readiness).

FastAPI-free by design: `health/router.py` wraps
``check_liveness``/``check_readiness`` in actual HTTP routes.

The spec's readiness response example only has four ``checks`` keys —
``database``, ``migrations``, ``data_source_registry``, ``data_root``
— not five. "Configuration loaded" is a precondition, not a runtime
check: `Settings` fails fast at process startup (M1.6.2), so if a
request is being served at all, configuration is already loaded by
definition.

``database``/``migrations`` checks are mandatory per spec. Callers
inject them as optional async callables so this module stays
FastAPI/database-free; when omitted, the check honestly reports
``not_configured``. ``health/router.py`` wires real ones for both.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

from trading_platform.core.config import Settings
from trading_platform.data_sources.config_loader import load_registry_from_yaml


class CheckStatus(StrEnum):
    OK = "ok"
    ERROR = "error"
    NOT_CONFIGURED = "not_configured"


@dataclass(frozen=True)
class CheckResult:
    status: CheckStatus
    detail: str | None = None


@dataclass(frozen=True)
class LivenessResult:
    status: CheckStatus


def check_liveness() -> LivenessResult:
    """Process is alive. No I/O, no external calls, ever (M1.21)."""

    return LivenessResult(status=CheckStatus.OK)


@dataclass(frozen=True)
class ReadinessResult:
    status: CheckStatus
    checks: dict[str, CheckStatus]

    @property
    def is_ready(self) -> bool:
        return self.status == CheckStatus.OK


DependencyCheck = Callable[[], Awaitable[CheckResult]]


async def check_readiness(
    settings: Settings,
    *,
    database_check: DependencyCheck | None = None,
    migration_check: DependencyCheck | None = None,
) -> ReadinessResult:
    """Process can serve application traffic (M1.21).

    Do not call every external data provider here — only the M0
    registry file is parsed, never a live provider request.
    """

    checks: dict[str, CheckStatus] = {
        "database": await _run_optional_check(database_check),
        "migrations": await _run_optional_check(migration_check),
        "data_source_registry": _check_data_source_registry(settings),
        "data_root": _check_data_root(settings),
    }
    overall = (
        CheckStatus.OK if all(s == CheckStatus.OK for s in checks.values()) else CheckStatus.ERROR
    )
    return ReadinessResult(status=overall, checks=checks)


async def _run_optional_check(check: DependencyCheck | None) -> CheckStatus:
    if check is None:
        return CheckStatus.NOT_CONFIGURED
    result = await check()
    return result.status


def _check_data_source_registry(settings: Settings) -> CheckStatus:
    try:
        load_registry_from_yaml(settings.data.source_config)
    except Exception:
        return CheckStatus.ERROR
    return CheckStatus.OK


def _check_data_root(settings: Settings) -> CheckStatus:
    root = settings.data.root
    if not root.is_dir():
        return CheckStatus.ERROR
    probe = root / f".health_check_{uuid.uuid4().hex}"
    try:
        probe.write_text("", encoding="utf-8")
        probe.unlink()
    except OSError:
        return CheckStatus.ERROR
    return CheckStatus.OK
