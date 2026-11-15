"""M1.21/M1.7.3: `health/router.py`'s `database_check` wiring.

Uses `app.dependency_overrides[get_database_check]` — the same
override mechanism this app already uses for `get_settings` — so
`check_readiness`'s aggregation logic is exercised end to end through
the real router without ever touching a real socket. The one test
that *does* hit the real, unwired engine (confirming the honest
failure a real caller sees in this environment) lives in
tests/integration/test_main.py instead, since it needs the real
lifespan, not a fake.
"""

from fastapi.testclient import TestClient

from trading_platform.health.router import (
    _make_database_check,
    _make_migration_check,
    get_database_check,
    get_migration_check,
)
from trading_platform.health.service import CheckResult, CheckStatus
from trading_platform.main import create_app


class _FakeConnection:
    async def __aenter__(self) -> "_FakeConnection":
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False

    async def execute(self, *args: object, **kwargs: object) -> None:
        return None


class _FakeEngine:
    def connect(self) -> _FakeConnection:
        return _FakeConnection()


def test_readiness_reports_ok_database_when_the_check_succeeds(settings_factory) -> None:
    app = create_app(settings_factory(app_env="test"))
    app.dependency_overrides[get_database_check] = lambda: _ok_check

    with TestClient(app) as client:
        response = client.get("/health/ready")

    body = response.json()
    assert body["checks"]["database"] == "ok"


def test_readiness_reports_error_database_when_the_check_fails(settings_factory) -> None:
    app = create_app(settings_factory(app_env="test"))
    app.dependency_overrides[get_database_check] = lambda: _error_check

    with TestClient(app) as client:
        response = client.get("/health/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["checks"]["database"] == "error"


def test_readiness_reports_not_configured_when_no_check_is_available(settings_factory) -> None:
    app = create_app(settings_factory(app_env="test"))
    app.dependency_overrides[get_database_check] = lambda: None

    with TestClient(app) as client:
        response = client.get("/health/ready")

    body = response.json()
    assert body["checks"]["database"] == "not_configured"


def test_get_database_check_returns_none_without_an_engine_on_app_state() -> None:
    """`main.py`'s lifespan always sets `app.state.db_engine` once
    wired, but `get_database_check` must degrade honestly rather than
    raise `AttributeError` if it's ever missing (e.g. a future test
    harness that builds a bare `FastAPI()` without running the real
    lifespan)."""

    class _FakeState:
        pass

    class _FakeApp:
        state = _FakeState()

    class _FakeRequest:
        app = _FakeApp()

    assert get_database_check(_FakeRequest()) is None  # type: ignore[arg-type]


async def test_make_database_check_reports_ok_for_a_real_successful_probe() -> None:
    """Exercises `_make_database_check`'s own `SELECT 1` probe
    directly (unlike the dependency-override tests above, which
    replace the whole check and never run this function's body) — the
    one path a real, unreachable PostgreSQL in this environment can
    never produce, so it needs a fake instead of a live connection."""

    check = _make_database_check(_FakeEngine())  # type: ignore[arg-type]
    result = await check()
    assert result.status == CheckStatus.OK


async def _ok_check() -> CheckResult:
    return CheckResult(status=CheckStatus.OK)


async def _error_check() -> CheckResult:
    return CheckResult(status=CheckStatus.ERROR, detail="simulated failure")


def test_readiness_is_ok_only_when_database_and_migrations_both_pass(settings_factory) -> None:
    app = create_app(settings_factory(app_env="test"))
    app.dependency_overrides[get_database_check] = lambda: _ok_check
    app.dependency_overrides[get_migration_check] = lambda: _ok_check
    with TestClient(app) as client:
        ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["checks"]["migrations"] == "ok"

    app.dependency_overrides[get_migration_check] = lambda: _error_check
    with TestClient(app) as client:
        behind = client.get("/health/ready")
    assert behind.status_code == 503
    assert behind.json()["checks"] == {**ready.json()["checks"], "migrations": "error"}


def test_get_migration_check_returns_none_without_an_engine_on_app_state() -> None:
    class _State: ...

    class _App:
        state = _State()

    class _Request:
        app = _App()

    assert get_migration_check(_Request()) is None  # type: ignore[arg-type]


class _VersionConnection(_FakeConnection):
    def __init__(self, version: str | None) -> None:
        self._version = version

    async def execute(self, *args: object, **kwargs: object) -> "_VersionResult":  # type: ignore[override]
        return _VersionResult(self._version)


class _VersionResult:
    def __init__(self, version: str | None) -> None:
        self._version = version

    def first(self) -> tuple[str] | None:
        return None if self._version is None else (self._version,)


class _VersionEngine:
    def __init__(self, version: str | None) -> None:
        self._version = version

    def connect(self) -> _VersionConnection:
        return _VersionConnection(self._version)


async def test_make_migration_check_compares_against_the_script_head() -> None:
    from trading_platform.db.migration_status import read_script_head

    head = read_script_head()
    assert head  # the repo has an initial migration

    ok = await _make_migration_check(_VersionEngine(head))()  # type: ignore[arg-type]
    assert ok.status == CheckStatus.OK

    behind = await _make_migration_check(_VersionEngine("deadbeef"))()  # type: ignore[arg-type]
    assert behind.status == CheckStatus.ERROR
    assert "deadbeef" in (behind.detail or "")

    empty = await _make_migration_check(_VersionEngine(None))()  # type: ignore[arg-type]
    assert empty.status == CheckStatus.ERROR
    assert "no migrations applied" in (empty.detail or "")
