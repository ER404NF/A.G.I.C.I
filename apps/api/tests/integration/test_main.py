"""M1.5.3/M1.5.4: the assembled FastAPI app, end to end via TestClient.

Deliberately does not mock the database engine main.py's lifespan
creates — readiness genuinely, honestly reports not-ready today
because no PostgreSQL is reachable in this environment, which the
tests assert as the correct behavior rather than papering over it. The
readiness-check *wiring itself* (does the right status come back when
a database check succeeds/fails) is covered separately, with fakes, in
tests/integration/test_health_router.py — this file only asserts what a real
caller sees against the real, unwired-to-a-live-database app.
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from trading_platform.main import create_app


@pytest.fixture
def client(settings_factory) -> TestClient:
    app = create_app(settings_factory(app_env="test"))
    with TestClient(app) as test_client:
        yield test_client


def test_health_live_is_always_ok(client: TestClient) -> None:
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_ready_is_honestly_503_without_a_reachable_database(client: TestClient) -> None:
    """M1.7.3's engine is really wired in (see main.py's lifespan). The
    fixture's throwaway secret file holds the password ``x``, which no
    real PostgreSQL role accepts, so both real, timeout-guarded probes
    fail whether or not a server is running locally."""

    response = client.get("/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "error"
    assert body["checks"]["database"] == "error"
    assert body["checks"]["migrations"] == "error"
    assert body["checks"]["data_source_registry"] == "ok"
    assert body["checks"]["data_root"] == "ok"


def test_system_info_matches_spec_shape(settings_factory) -> None:
    app = create_app(settings_factory(app_name="trading-platform", app_env="development"))
    with TestClient(app) as client:
        response = client.get("/api/v1/system/info")
    assert response.status_code == 200
    assert response.json() == {
        "app": "trading-platform",
        "version": "0.1.0",
        "environment": "development",
        "api_version": "v1",
    }


def test_auth_and_jobs_routes_are_registered_and_protected(client: TestClient) -> None:
    # M1.8.8: registered now — an empty body is a validation error, not a 404.
    assert client.post("/api/v1/auth/login").status_code == 422
    assert client.get("/api/v1/auth/me").status_code == 401
    # M1.15.4: the job routes exist and demand an authenticated owner.
    assert client.get(f"/api/v1/jobs/{uuid.uuid4()}").status_code == 401
    assert client.post("/api/v1/jobs/self-test", json={}).status_code == 401


def test_response_carries_a_generated_request_id(client: TestClient) -> None:
    response = client.get("/health/live")
    request_id = response.headers["X-Request-ID"]
    assert uuid.UUID(request_id)  # raises if not a valid UUID


def test_trusted_incoming_request_id_is_echoed_back(client: TestClient) -> None:
    incoming = str(uuid.uuid4())
    response = client.get("/health/live", headers={"X-Request-ID": incoming})
    assert response.headers["X-Request-ID"] == incoming


def test_malformed_incoming_request_id_is_replaced_not_trusted(client: TestClient) -> None:
    response = client.get("/health/live", headers={"X-Request-ID": "not-a-uuid"})
    returned = response.headers["X-Request-ID"]
    assert returned != "not-a-uuid"
    assert uuid.UUID(returned)


def test_api_error_renders_the_spec_envelope(settings_factory) -> None:
    from trading_platform.api.errors import ApiError, ErrorCode

    app = create_app(settings_factory(app_env="test"))

    @app.get("/_test/boom")
    def boom() -> None:
        raise ApiError(ErrorCode.RESOURCE_NOT_FOUND, "widget not found")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/boom")

    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "RESOURCE_NOT_FOUND"
    assert body["error"]["message"] == "widget not found"
    assert uuid.UUID(body["error"]["request_id"])
    assert body["error"]["details"] is None


def test_unhandled_exception_never_leaks_its_message(settings_factory) -> None:
    app = create_app(settings_factory(app_env="test"))

    @app.get("/_test/crash")
    def crash() -> None:
        raise ValueError("super secret internal detail")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/crash")

    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "INTERNAL_ERROR"
    assert "super secret internal detail" not in response.text


def test_validation_error_never_forwards_raw_input_value(settings_factory) -> None:
    from pydantic import BaseModel

    app = create_app(settings_factory(app_env="test"))

    class Payload(BaseModel):
        password: str
        count: int

    @app.post("/_test/validate")
    def validate(payload: Payload) -> dict[str, str]:
        return {"ok": "true"}

    with TestClient(app) as client:
        response = client.post(
            "/_test/validate", json={"password": "hunter2-should-not-leak", "count": "not-an-int"}
        )

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert "hunter2-should-not-leak" not in response.text
    assert all("input" not in err for err in body["error"]["details"]["errors"])


def test_cors_is_registered_only_in_development(settings_factory) -> None:
    dev_app = create_app(settings_factory(app_env="development"))
    with TestClient(dev_app) as dev_client:
        dev_response = dev_client.get("/health/live", headers={"Origin": "http://127.0.0.1:5173"})
    assert "access-control-allow-origin" in dev_response.headers

    test_app = create_app(settings_factory(app_env="test"))
    with TestClient(test_app) as test_client:
        test_response = test_client.get("/health/live", headers={"Origin": "http://127.0.0.1:5173"})
    assert "access-control-allow-origin" not in test_response.headers


def test_cors_never_wildcards_methods_or_headers(settings_factory) -> None:
    """M1.10: 'allow_methods = explicit needed methods' / 'allow_headers
    = explicit needed headers including X-CSRF-Token' — never '*',
    which FastAPI's own docs say cannot be paired with credentialed
    cookie requests."""

    app = create_app(settings_factory(app_env="development"))
    with TestClient(app) as client:
        response = client.options(
            "/health/live",
            headers={
                "Origin": "http://127.0.0.1:5173",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-CSRF-Token",
            },
        )
    assert response.status_code == 200
    allowed_methods = response.headers["access-control-allow-methods"]
    allowed_headers = response.headers["access-control-allow-headers"].lower()
    assert "*" not in allowed_methods
    assert "*" not in allowed_headers
    assert "x-csrf-token" in allowed_headers


def test_openapi_schema_is_exposed(client: TestClient) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json()["info"]["version"] == "0.1.0"


def test_security_headers_are_present_on_every_response(client: TestClient) -> None:
    """M1.31: the headers that don't depend on HTTPS or a real frontend
    existing yet — present regardless of environment."""

    response = client.get("/health/live")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "same-origin"
    assert "geolocation=()" in response.headers["permissions-policy"]


def test_security_headers_present_even_on_an_error_response(settings_factory) -> None:
    app = create_app(settings_factory(app_env="test"))

    @app.get("/_test/crash-for-security-headers")
    def crash() -> None:
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/crash-for-security-headers")

    assert response.status_code == 500
    assert response.headers["x-content-type-options"] == "nosniff"


JSON_CSP = "default-src 'none'; frame-ancestors 'none'"


def test_json_responses_carry_a_content_security_policy_that_allows_nothing(
    client: TestClient,
) -> None:
    """M1.31 / CLOSEOUT 01-02: a JSON API response may not load or frame anything."""

    for path in ("/health/live", "/openapi.json", "/api/v1/does-not-exist"):
        response = client.get(path)
        assert response.headers["content-security-policy"] == JSON_CSP, path
        assert "application/json" in response.headers["content-type"], path


def test_a_validation_error_and_an_unhandled_error_carry_the_policy_too(settings_factory) -> None:
    app = create_app(settings_factory(app_env="test"))

    @app.get("/_test/crash-for-csp")
    def crash() -> None:
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as client:
        crashed = client.get("/_test/crash-for-csp")
        missing = client.get("/api/v1/does-not-exist")

    assert crashed.status_code == 500
    assert crashed.headers["content-security-policy"] == JSON_CSP
    assert missing.status_code == 404
    assert missing.headers["content-security-policy"] == JSON_CSP


def test_the_html_api_documentation_page_is_not_broken_by_the_json_policy(
    client: TestClient,
) -> None:
    """Swagger UI loads its script from a CDN: a policy of 'none' would blank the page."""

    response = client.get("/docs")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "content-security-policy" not in response.headers
    assert response.headers["x-content-type-options"] == "nosniff"


def test_a_header_a_route_sets_itself_is_never_overwritten(settings_factory) -> None:
    from fastapi.responses import JSONResponse

    app = create_app(settings_factory(app_env="test"))

    @app.get("/_test/own-headers")
    def own_headers() -> JSONResponse:
        return JSONResponse(
            {"ok": True},
            headers={
                "X-Frame-Options": "SAMEORIGIN",
                "Content-Security-Policy": "default-src 'self'",
            },
        )

    with TestClient(app) as client:
        response = client.get("/_test/own-headers")

    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert response.headers["content-security-policy"] == "default-src 'self'"
    assert response.headers["x-content-type-options"] == "nosniff"  # the rest are still added


def test_hsts_is_sent_only_on_a_request_that_really_arrived_over_https(settings_factory) -> None:
    app = create_app(settings_factory(app_env="test"))

    with TestClient(app, base_url="http://testserver") as plain:
        over_http = plain.get("/health/live")
    with TestClient(app, base_url="https://testserver") as secure:
        over_https = secure.get("/health/live")

    assert "strict-transport-security" not in over_http.headers
    assert over_https.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"


def test_request_id_present_even_on_an_unhandled_exception_response(settings_factory) -> None:
    """Regression test for a real bug: Starlette routes a handler
    registered for the bare ``Exception`` class through
    ``ServerErrorMiddleware``, which sits *outside* every
    ``add_middleware()``-registered layer — so ``RequestContextMiddleware``
    structurally cannot stamp ``X-Request-ID`` on this response via its
    ``send`` wrapper (confirmed directly: that wrapper is never invoked
    for this path). The header must come from the exception handler
    itself instead."""

    app = create_app(settings_factory(app_env="test"))

    @app.get("/_test/crash-for-request-id")
    def crash() -> None:
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/crash-for-request-id")

    assert response.status_code == 500
    assert uuid.UUID(response.headers["x-request-id"])
    assert response.headers["x-request-id"] == response.json()["error"]["request_id"]


def test_telemetry_is_not_configured_when_disabled(settings_factory) -> None:
    """M1.20: telemetry must default to a genuine no-op, verified
    end-to-end through the real app lifespan (not just telemetry.py in
    isolation)."""
    from trading_platform.observability import telemetry

    telemetry._tracer_provider = None
    app = create_app(settings_factory(app_env="test", otel_enabled=False))
    with TestClient(app) as client:
        assert telemetry._tracer_provider is None
        client.get("/health/live")
    assert telemetry._tracer_provider is None


def test_telemetry_is_configured_on_startup_and_shut_down_on_exit_when_enabled(
    settings_factory,
) -> None:
    from trading_platform.observability import telemetry

    telemetry._tracer_provider = None
    app = create_app(settings_factory(app_env="test", otel_enabled=True))
    try:
        with TestClient(app) as client:
            assert telemetry._tracer_provider is not None
            client.get("/health/live")
        assert telemetry._tracer_provider is None
    finally:
        telemetry.shutdown_telemetry()  # in case an assertion above failed mid-lifespan
