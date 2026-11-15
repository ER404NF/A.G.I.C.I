"""M1.5.4 / M1.53: "Every application endpoint except health/metrics must
begin with /api/v1. Never ship unversioned business endpoints."

Asserts against the app's public OpenAPI paths (FastAPI wraps included
routers in private types, so walking ``app.routes`` no longer exposes
their paths). The WebSocket path is not part of OpenAPI; its exact URL is
exercised by tests/integration/test_system_ws.py."""

from __future__ import annotations

from trading_platform.core.constants import API_VERSION_PREFIX
from trading_platform.main import create_app

_HEALTH_PREFIX = "/health/"


def _paths(settings_factory) -> set[str]:
    app = create_app(settings_factory(app_env="test"))
    return set(app.openapi()["paths"])


def test_every_application_route_is_under_the_version_prefix(settings_factory) -> None:
    offenders = [
        path
        for path in _paths(settings_factory)
        if not path.startswith(f"{API_VERSION_PREFIX}/") and not path.startswith(_HEALTH_PREFIX)
    ]
    assert not offenders, f"unversioned application routes: {offenders}"


def test_the_expected_v1_routes_exist(settings_factory) -> None:
    paths = _paths(settings_factory)
    assert {
        "/api/v1/auth/login",
        "/api/v1/auth/logout",
        "/api/v1/auth/me",
        "/api/v1/jobs/self-test",
        "/api/v1/jobs/{job_id}",
        "/api/v1/system/info",
    } <= paths
    assert {"/health/live", "/health/ready"} <= paths


def test_there_is_no_public_registration_route(settings_factory) -> None:
    """M1.8.3: "No public /register endpoint"."""

    # "registry" (the M6 indicator registry, M6.129) is not account registration
    assert not [p for p in _paths(settings_factory) if "register" in p or "signup" in p]
