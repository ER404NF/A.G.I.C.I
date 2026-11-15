"""M1.8.5/M1.8.7/M1.8.8/M1.9: the auth HTTP surface, end to end through
the real app, cookies, CSRF and dependencies — with only persistence
swapped for the in-memory fake (live SQL is verified separately)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from tests.unit.auth.fakes import PASSWORD, T0, FakeAuthRepository, FakeSession
from trading_platform.api.dependencies import get_clock
from trading_platform.auth.dependencies import get_auth_service, require_owner
from trading_platform.auth.service import AuthService
from trading_platform.core.clock import FrozenClock
from trading_platform.db.models.user import User
from trading_platform.main import create_app

DEV_COOKIE = "trading_session_dev"


@pytest.fixture
def env(settings_factory):
    settings = settings_factory(
        session_cookie_name=DEV_COOKIE,
        session_cookie_secure=False,
        app_frontend_origin="http://localhost:5173",
    )
    app = create_app(settings)
    repo = FakeAuthRepository()
    repo.add_user()
    clock = FrozenClock(T0)
    session = FakeSession()

    def _service() -> AuthService:
        return AuthService(
            repository=repo,  # type: ignore[arg-type]
            session=session,
            settings=settings,
            clock=clock,
            limiter=app.state.login_rate_limiter,
        )

    app.dependency_overrides[get_auth_service] = _service
    app.dependency_overrides[get_clock] = lambda: clock

    @app.get("/_owner_only")
    async def owner_only(user: User = Depends(require_owner)) -> dict[str, str]:  # noqa: B008
        return {"email": user.email}

    with TestClient(app) as client:
        yield client, repo, clock, settings


def _login(client: TestClient, password: str = PASSWORD, email: str = "owner@example.com"):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def test_login_returns_user_and_sets_hardened_cookies(env) -> None:
    client, repo, _, _ = env
    response = _login(client)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"user"}
    assert set(body["user"]) == {"id", "email", "is_owner"}
    assert body["user"]["email"] == "owner@example.com" and body["user"]["is_owner"] is True
    assert PASSWORD not in response.text
    assert response.headers["cache-control"] == "no-store"

    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith(f"{DEV_COOKIE}="))
    csrf_cookie = next(c for c in cookies if c.startswith("trading_csrf="))
    lowered = session_cookie.lower()
    assert "httponly" in lowered and "samesite=strict" in lowered and "path=/" in lowered
    assert "domain" not in lowered and "secure" not in lowered  # dev-only exception (M1.8.5)
    assert "httponly" not in csrf_cookie.lower()  # the UI must be able to read it
    assert "samesite=strict" in csrf_cookie.lower()
    (stored,) = repo.sessions.values()
    assert client.cookies[DEV_COOKIE] not in (stored.session_token_hash,)


def test_production_style_cookie_is_secure_and_host_prefixed(settings_factory) -> None:
    settings = settings_factory(app_env="production")  # __Host- name, Secure on
    app = create_app(settings)
    repo = FakeAuthRepository()
    repo.add_user()
    clock = FrozenClock(T0)
    app.dependency_overrides[get_auth_service] = lambda: AuthService(
        repository=repo,  # type: ignore[arg-type]
        session=FakeSession(),
        settings=settings,
        clock=clock,
        limiter=app.state.login_rate_limiter,
    )
    with TestClient(app, base_url="https://testserver") as client:
        response = _login(client)
    cookie = next(
        c
        for c in response.headers.get_list("set-cookie")
        if c.startswith("__Host-trading_session=")
    )
    lowered = cookie.lower()
    assert "secure" in lowered and "httponly" in lowered and "samesite=strict" in lowered
    assert "domain" not in lowered and "path=/" in lowered


def test_bad_credentials_give_the_constant_shape_and_no_cookie(env) -> None:
    client, _, _, _ = env
    wrong = _login(client, password="nope")
    unknown = _login(client, email="ghost@example.com")

    for response in (wrong, unknown):
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "AUTH_INVALID_CREDENTIALS"
        assert response.json()["error"]["message"] == "Invalid email or password."
        assert "set-cookie" not in response.headers
    assert wrong.json()["error"].keys() == unknown.json()["error"].keys()


def test_login_validation_error_never_echoes_the_password(env) -> None:
    client, _, _, _ = env
    response = client.post(
        "/api/v1/auth/login", json={"email": "a@b.co", "password": "", "x": PASSWORD}
    )
    assert response.status_code == 422
    assert PASSWORD not in response.text


def test_repeated_failures_return_429(env) -> None:
    client, _, _, _ = env
    for _ in range(5):
        assert _login(client, password="nope").status_code == 401
    blocked = _login(client, password=PASSWORD)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMITED"


def test_me_requires_a_session_and_returns_only_identity(env) -> None:
    client, _, _, _ = env
    anonymous = client.get("/api/v1/auth/me")
    assert anonymous.status_code == 401
    assert anonymous.json()["error"]["code"] == "AUTH_REQUIRED"

    _login(client)
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert set(me.json()) == {"id", "email", "is_owner"}
    assert me.headers["cache-control"] == "no-store"


def test_garbage_cookie_is_auth_required(env) -> None:
    client, _, _, _ = env
    client.cookies.set(DEV_COOKIE, "garbage")
    assert client.get("/api/v1/auth/me").status_code == 401


def test_expired_session_reports_session_expired(env) -> None:
    client, _, clock, settings = env
    _login(client)
    clock.advance(timedelta(seconds=settings.session_idle_ttl_seconds + 1))
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_SESSION_EXPIRED"


def test_logout_needs_a_session_and_csrf_then_revokes_and_clears_cookies(env) -> None:
    client, repo, _, _ = env

    assert client.post("/api/v1/auth/logout").status_code == 401  # no session

    _login(client)
    csrf = client.cookies["trading_csrf"]

    missing = client.post("/api/v1/auth/logout")
    assert missing.status_code == 403 and missing.json()["error"]["code"] == "CSRF_INVALID"
    wrong = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "forged"})
    assert wrong.status_code == 403
    assert client.get("/api/v1/auth/me").status_code == 200  # still signed in

    ok = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert ok.status_code == 204
    cleared = ok.headers.get_list("set-cookie")
    assert any(c.startswith(f"{DEV_COOKIE}=") and "max-age=0" in c.lower() for c in cleared)
    assert any(c.startswith("trading_csrf=") and "max-age=0" in c.lower() for c in cleared)

    (stored,) = repo.sessions.values()
    assert stored.revoked_at is not None
    assert [e.operation for e in repo.audit if e.category == "csrf"] == ["rejected", "rejected"]
    assert repo.audit[-1].category == "logout"


def test_csrf_token_from_another_session_is_rejected(env) -> None:
    client, _, _, _ = env
    _login(client)
    stale_csrf = client.cookies["trading_csrf"]
    other = TestClient(client.app)
    other.__enter__()
    try:
        _login(other)
        response = other.post("/api/v1/auth/logout", headers={"X-CSRF-Token": stale_csrf})
    finally:
        other.__exit__(None, None, None)
    assert response.status_code == 403


def test_foreign_origin_is_rejected_even_with_a_valid_csrf_token(env) -> None:
    client, repo, _, _ = env
    _login(client)
    csrf = client.cookies["trading_csrf"]

    evil = client.post(
        "/api/v1/auth/logout", headers={"X-CSRF-Token": csrf, "Origin": "https://evil.example"}
    )
    assert evil.status_code == 403
    assert repo.audit[-1].metadata_ == {"reason": "origin_mismatch"}

    good = client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": csrf, "Origin": "http://localhost:5173"},
    )
    assert good.status_code == 204


def test_owner_dependency_guards_business_routes(env) -> None:
    client, repo, _, _ = env
    assert client.get("/_owner_only").status_code == 401
    _login(client)
    assert client.get("/_owner_only").json() == {"email": "owner@example.com"}

    next(iter(repo.users.values())).is_owner = False
    forbidden = client.get("/_owner_only")
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "AUTH_FORBIDDEN"


def test_get_db_dependency_yields_and_rolls_back_on_error() -> None:
    """`api.dependencies.get_db` wires the app-state session factory."""

    import asyncio

    from trading_platform.api.dependencies import get_db

    class _Session:
        rolled_back = False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def rollback(self) -> None:
            _Session.rolled_back = True

    class _State:
        session_factory = staticmethod(lambda: _Session())

    class _App:
        state = _State()

    class _Request:
        app = _App()

    async def _run() -> None:
        gen = get_db(_Request())  # type: ignore[arg-type]
        session = await anext(gen)
        assert isinstance(session, _Session)
        with pytest.raises(RuntimeError):
            await gen.athrow(RuntimeError("boom"))

    asyncio.run(_run())
    assert _Session.rolled_back
