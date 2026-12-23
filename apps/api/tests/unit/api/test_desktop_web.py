"""The installed app's one origin (ADR-0103): page, API, Host check, content policy."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tests.unit.auth.fakes import build_auth_app

PORT = 47999
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture
def web_root(tmp_path: Path) -> Path:
    root = tmp_path / "web"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><title>app</title>", encoding="utf-8")
    (root / "assets" / "index-abc123.js").write_text("export {}", encoding="utf-8")
    (root / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (root / "notes.secret").write_text("not a web file", encoding="utf-8")
    (tmp_path / "settings.env").write_text("TIINGO_API_KEY=x", encoding="utf-8")
    return root


def desktop(web_root: Path, **more: object) -> dict[str, object]:
    return {
        "app_env": "production",
        "app_host": "127.0.0.1",
        "app_port": PORT,
        "app_frontend_origin": BASE,
        "desktop_mode": True,
        "desktop_web_root": web_root,
        "session_cookie_name": "agici_session",
        "session_cookie_secure": False,
        **more,
    }


@pytest.fixture
def app(settings_factory, web_root: Path):  # type: ignore[no-untyped-def]
    return build_auth_app(settings_factory, **desktop(web_root))[0]


@pytest.fixture
def client(app) -> httpx.AsyncClient:  # type: ignore[no-untyped-def]
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE)


@pytest.mark.parametrize("path", ["/", "/index.html", "/app", "/app/news", "/setup", "/apiary"])
async def test_pages_get_the_app_uncached_with_its_policy(
    client: httpx.AsyncClient, path: str
) -> None:
    response = await client.get(path)
    assert response.status_code == 200 and "<title>app</title>" in response.text
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["cache-control"] == "no-cache"
    policy = dict(p.split(" ", 1) for p in response.headers["content-security-policy"].split("; "))
    assert policy["default-src"] == policy["frame-ancestors"] == policy["object-src"] == "'none'"
    assert policy["script-src"] == "'self'"
    assert f"ws://127.0.0.1:{PORT}" in policy["connect-src"]


async def test_hashed_files_are_kept_for_ever_with_the_right_type(
    client: httpx.AsyncClient,
) -> None:
    script = await client.get("/assets/index-abc123.js")
    assert script.headers["content-type"] == "text/javascript; charset=utf-8"
    assert "immutable" in script.headers["cache-control"]
    assert script.headers["x-content-type-options"] == "nosniff"
    icon = await client.get("/favicon.svg")
    assert icon.headers["content-type"] == "image/svg+xml"
    assert icon.headers["cache-control"] == "no-cache"
    head = await client.head("/assets/index-abc123.js")
    assert head.status_code == 200 and head.content == b""


@pytest.mark.parametrize(
    "path", ["/api", "/api/v1/nope", "/health/nope", "/assets/gone-1.js", "/robots.txt"]
)
async def test_the_server_paths_and_missing_files_stay_json_404(
    client: httpx.AsyncClient, path: str
) -> None:
    response = await client.get(path)
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


async def test_the_api_still_answers_and_a_wrong_method_is_not_a_page(
    client: httpx.AsyncClient,
) -> None:
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    assert (await client.get("/api/v1/auth/login")).status_code == 405
    assert (await client.post("/app/news")).status_code == 404
    assert (await client.get("/api/v1/openapi.json")).status_code == 404


@pytest.mark.parametrize(
    "raw",
    [
        b"/../settings.env",
        b"/assets/../../settings.env",
        b"/assets/..%2f..%2fsettings.env",
        b"/..%5csettings.env",
        b"/%2e%2e/settings.env",
        b"//settings.env",
        b"/notes.secret",
    ],
)
async def test_no_path_reaches_a_file_outside_the_build(app, raw: bytes) -> None:  # type: ignore[no-untyped-def]
    from urllib.parse import unquote

    sent: list[dict[str, object]] = []
    scope = {
        "type": "http",
        "method": "GET",
        "path": unquote(raw.decode()),
        "raw_path": raw,
        "query_string": b"",
        "headers": [(b"host", f"127.0.0.1:{PORT}".encode())],
        "scheme": "http",
        "http_version": "1.1",
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", PORT),
    }

    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    await app(scope, receive, send)
    body = b"".join(m.get("body", b"") for m in sent)  # type: ignore[misc]
    assert b"TIINGO" not in body and b"not a web file" not in body
    assert sent[0]["status"] == 404


@pytest.mark.parametrize("host", ["evil.example", f"evil.example:{PORT}", "127.0.0.1", "", "[::1]"])
async def test_any_other_host_name_is_refused(client: httpx.AsyncClient, host: str) -> None:
    for path in ("/", "/api/v1/setup/first-run", "/health/live"):
        response = await client.get(path, headers={"Host": host})
        assert response.status_code == 403 and "<title>" not in response.text


async def test_localhost_is_ours_too(client: httpx.AsyncClient) -> None:
    assert (await client.get("/", headers={"Host": f"LOCALHOST:{PORT}"})).status_code == 200


def test_a_socket_with_another_host_name_is_closed(app) -> None:  # type: ignore[no-untyped-def]
    with (
        pytest.raises(WebSocketDisconnect) as closed,
        TestClient(app).websocket_connect("/api/v1/ws/system", headers={"Host": "evil.example"}),
    ):
        pass
    assert closed.value.code == 1008


@pytest.mark.parametrize(
    "wrong",
    [
        {"app_host": "0.0.0.0"},  # noqa: S104
        {"app_frontend_origin": "http://127.0.0.1:1"},
        {"desktop_web_root": None},
        {"desktop_owner_token_sha256": "short"},
    ],
)
def test_desktop_mode_refuses_unsafe_settings(settings_factory, web_root: Path, wrong) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValidationError):
        settings_factory(**desktop(web_root, **wrong))


def test_the_plain_http_cookie_is_for_the_desktop_only(settings_factory, web_root: Path) -> None:  # type: ignore[no-untyped-def]
    assert not settings_factory(**desktop(web_root)).session.cookie_secure
    with pytest.raises(ValidationError, match="SESSION_COOKIE_SECURE"):
        settings_factory(app_env="production", session_cookie_secure=False)


def test_coinbase_cannot_be_switched_on_in_the_desktop_app(settings_factory, web_root) -> None:  # type: ignore[no-untyped-def]
    on = {"market_data_coinbase_enabled": True}
    assert not settings_factory(**desktop(web_root, **on)).market_data_coinbase_enabled
    assert settings_factory(**on).market_data_coinbase_enabled
    assert not settings_factory().market_data_coinbase_enabled


async def test_outside_the_desktop_nothing_is_served_and_nothing_is_changed(  # type: ignore[no-untyped-def]
    settings_factory,
) -> None:
    app, *_ = build_auth_app(settings_factory)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://anything"
    ) as client:
        assert (await client.get("/")).status_code == 404
