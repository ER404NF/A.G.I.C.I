"""M1.43 Security tests — spec/milestones/M01.md's own 16-item list,
framed as "release gates, not optional examples."

Each of the 16 required checks gets its own test function, named after
the spec's own wording, so the checklist itself is auditable in one
place (the same pattern `test_m0_acceptance.py` already uses for M0's
AT scenarios). Checks that need infrastructure this codebase doesn't
have yet are `pytest.mark.skip`, not silently omitted — a skip is a
visible, honest "not yet," not a false pass. The auth/session/CSRF/
owner checks (5-11, 13) run against the real app with persistence
swapped for the in-memory fakes in tests/unit/auth/fakes.py.
"""

import json
import logging
from datetime import timedelta

from argon2 import PasswordHasher
from fastapi import Depends
from fastapi.testclient import TestClient

from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.auth.dependencies import require_owner
from trading_platform.core import logging as tp_logging
from trading_platform.core.logging import LogEvent, configure_logging, log_event
from trading_platform.core.security import (
    generate_session_token,
    hash_password,
    hash_session_token,
    password_needs_rehash,
    verify_password,
)
from trading_platform.db.models.auth_session import AuthSession
from trading_platform.db.models.user import User
from trading_platform.main import create_app


# 1. password hash is not equal to password
def test_password_hash_is_not_equal_to_password() -> None:
    password = "correct horse battery staple"
    assert hash_password(password) != password


# 2. wrong password rejected
def test_wrong_password_rejected() -> None:
    hashed = hash_password("the-real-password")
    assert verify_password(hashed, "a-guessed-password") is False


# 3. password hash rehash path
def test_password_hash_rehash_path() -> None:
    weaker_hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    stale_hash = weaker_hasher.hash("hunter2")
    assert password_needs_rehash(stale_hash) is True

    fresh_hash = hash_password("hunter2")
    assert password_needs_rehash(fresh_hash) is False


# 4. raw session token not persisted
def test_raw_session_token_not_persisted() -> None:
    """``auth_sessions`` has a column for the token's *hash*, and no
    column that could hold the raw token itself."""

    column_names = set(AuthSession.__table__.columns.keys())
    assert "session_token_hash" in column_names
    assert "token" not in column_names
    assert "session_token" not in column_names
    assert "raw_token" not in column_names

    token = generate_session_token()
    hashed = hash_session_token(token)
    assert token not in hashed


# 5-7. cookie attributes (HttpOnly / Secure / SameSite)
def test_session_cookie_httponly_secure_samesite_in_production_config(settings_factory) -> None:
    app, _, _, _ = build_auth_app(settings_factory, app_env="production")
    with TestClient(app, base_url="https://testserver") as client:
        response = client.post(
            "/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD}
        )
    cookie = next(
        c
        for c in response.headers.get_list("set-cookie")
        if c.startswith("__Host-trading_session=")
    ).lower()
    assert "httponly" in cookie  # 5
    assert "secure" in cookie  # 6
    assert "samesite=strict" in cookie  # 7
    assert "domain" not in cookie and "path=/" in cookie  # __Host- prerequisites


def _signed_in_client(settings_factory):  # type: ignore[no-untyped-def]
    app, repo, clock, settings = build_auth_app(
        settings_factory,
        session_cookie_name="trading_session_dev",
        session_cookie_secure=False,
    )
    client = TestClient(app)
    client.__enter__()
    response = client.post(
        "/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD}
    )
    assert response.status_code == 200
    return client, repo, clock, settings


# 8. session revoked after logout
def test_session_revoked_after_logout(settings_factory) -> None:
    client, repo, _, _ = _signed_in_client(settings_factory)
    with client:
        stale_cookie = client.cookies["trading_session_dev"]
        logout = client.post(
            "/api/v1/auth/logout", headers={"X-CSRF-Token": client.cookies["trading_csrf"]}
        )
        assert logout.status_code == 204
        assert next(iter(repo.sessions.values())).revoked_at is not None

        client.cookies.set("trading_session_dev", stale_cookie)  # replay the old cookie
        assert client.get("/api/v1/auth/me").status_code == 401


# 9. expired session rejected
def test_expired_session_rejected(settings_factory) -> None:
    client, _, clock, settings = _signed_in_client(settings_factory)
    with client:
        clock.advance(timedelta(seconds=settings.session_absolute_ttl_seconds))
        response = client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_SESSION_EXPIRED"


# 10-11. CSRF missing/invalid rejected on a state-changing endpoint
def test_csrf_missing_and_invalid_rejected(settings_factory) -> None:
    client, _, _, _ = _signed_in_client(settings_factory)
    with client:
        missing = client.post("/api/v1/auth/logout")  # 10
        invalid = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "forged"})  # 11
        assert client.get("/api/v1/auth/me").status_code == 200  # neither logged us out
    for response in (missing, invalid):
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "CSRF_INVALID"


# 13. unauthorized owner endpoint rejected
def test_unauthorized_owner_endpoint_rejected(settings_factory) -> None:
    app, repo, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )

    @app.get("/_owner_probe")
    async def owner_probe(user: User = Depends(require_owner)) -> dict[str, bool]:  # noqa: B008
        return {"ok": user.is_owner}

    with TestClient(app) as client:
        assert client.get("/_owner_probe").status_code == 401  # anonymous
        client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
        assert client.get("/_owner_probe").json() == {"ok": True}
        next(iter(repo.users.values())).is_owner = False  # demoted: authenticated, not owner
        forbidden = client.get("/_owner_probe")
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "AUTH_FORBIDDEN"


# 12. CORS unknown origin rejected
def test_cors_rejects_an_unknown_origin(settings_factory) -> None:
    app = create_app(
        settings_factory(app_env="development", app_frontend_origin="http://localhost:5173")
    )
    with TestClient(app) as client:
        response = client.get("/health/live", headers={"Origin": "http://attacker.example"})
    assert "access-control-allow-origin" not in response.headers


# 14. OpenAPI does not expose secret fields
def test_openapi_schema_does_not_expose_secret_fields(settings_factory) -> None:
    secret_markers = (
        "password",
        "password_hash",
        "session_token",
        "session_token_hash",
        "csrf_secret",
        "api_key",
        "refresh_token",
        "authorization",
    )
    app = create_app(settings_factory(app_env="test"))
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()

    for schema_name, definition in schema.get("components", {}).get("schemas", {}).items():
        for property_name in definition.get("properties", {}):
            normalized = property_name.lower().replace("-", "_")
            if (schema_name, normalized) in {
                ("LoginRequest", "password"),
                ("OwnerCreateIn", "password"),
                ("PasswordResetIn", "password"),
            }:
                # M1.8.8's login *input* must carry the password; the
                # check is about fields the API *returns* or stores.
                # The first-run and password-reset forms (ADR-0103) are
                # inputs for the same reason: approved by the owner
                # 2026-12-23. test_password_inputs.py checks that no
                # response can hold any of the three.
                continue
            assert normalized not in secret_markers, (
                f"{schema_name}.{property_name} looks like a secret field "
                "exposed in the OpenAPI schema"
            )


# 15. logs do not contain password/session token
def test_logs_do_not_contain_password_or_session_token(settings_factory) -> None:
    settings = settings_factory(app_env="test")
    tp_logging._active_handler = None
    configure_logging(settings, force=True)

    records: list[str] = []
    handler = logging.Handler()
    handler.setFormatter(tp_logging.JsonFormatter())
    handler.emit = lambda record: records.append(handler.format(record))  # type: ignore[method-assign]
    logging.getLogger().addHandler(handler)

    logger = logging.getLogger("trading_platform.test.security_gate")
    raw_password = "super-secret-password-value"
    raw_token = generate_session_token()
    try:
        log_event(
            logger,
            logging.INFO,
            LogEvent.AUTH_LOGIN_FAILED,
            "login attempt",
            password=raw_password,
            session_token=raw_token,
        )
    finally:
        logging.getLogger().removeHandler(handler)
        tp_logging._active_handler = None

    assert records, "expected at least one log record"
    for formatted in records:
        assert raw_password not in formatted
        assert raw_token not in formatted
        payload = json.loads(formatted)
        assert payload.get("password") == "<redacted>"
        assert payload.get("session_token") == "<redacted>"


# 16. error response contains no stack trace
def test_error_response_contains_no_stack_trace(settings_factory) -> None:
    app = create_app(settings_factory(app_env="test"))

    @app.get("/_test/crash-for-security-gate")
    def crash() -> None:
        raise RuntimeError("internal detail that must never reach the client")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/crash-for-security-gate")

    assert response.status_code == 500
    text = response.text
    assert "Traceback" not in text
    assert "RuntimeError" not in text
    assert "internal detail" not in text
    assert ".py" not in text  # no file path leaked from a traceback frame
