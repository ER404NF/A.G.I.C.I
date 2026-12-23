"""The /api/v1/local-ai routes: owner only, list-only downloads, one download at a time."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest

from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.routes.local_ai import get_hardware, get_ollama_client, get_pull_manager
from trading_platform.local_ai.hardware import Hardware
from trading_platform.local_ai.ollama import OllamaClient, PullManager

FATHER = Hardware(8.0, "cpu", 8, "gpu", 8.0, False, 200.0, "models")


def ollama_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/version":
        return httpx.Response(200, json={"version": "0.40.22"})
    if request.url.path == "/api/tags":
        return httpx.Response(200, json={"models": [{"name": "qwen3:4b", "size": 2_500_000_000}]})
    return httpx.Response(200, content=b'{"status":"success"}')


@pytest.fixture
async def client(settings_factory) -> AsyncIterator[tuple[httpx.AsyncClient, PullManager]]:  # type: ignore[no-untyped-def]
    app, repo, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )
    manager = PullManager()
    fake = OllamaClient("http://127.0.0.1:11434", transport=httpx.MockTransport(ollama_handler))
    app.dependency_overrides[get_hardware] = lambda: FATHER
    app.dependency_overrides[get_ollama_client] = lambda: fake
    app.dependency_overrides[get_pull_manager] = lambda: manager
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
    assert (await http.get("/api/v1/local-ai")).status_code == 401
    owner = next(iter(repo.users.values()))
    await http.post("/api/v1/auth/login", json={"email": owner.email, "password": PASSWORD})
    refused = await http.post("/api/v1/local-ai/pulls", json={"tag": "qwen3:8b"})
    assert refused.status_code == 403 and manager.active() is None  # no CSRF token
    http.headers["X-CSRF-Token"] = http.cookies["trading_csrf"]
    try:
        yield http, manager
    finally:
        await http.aclose()


async def test_report_shows_machine_limits_and_one_recommendation(client) -> None:  # type: ignore[no-untyped-def]
    http, _ = client
    body = (await http.get("/api/v1/local-ai")).json()
    assert body["ollama_running"] is True
    assert body["hardware"]["vram_gb"] == 8.0
    assert (body["capacity"]["chats"], body["capacity"]["browsers"]) == (3, 1)
    recommended = [m["tag"] for m in body["models"] if m["recommended"]]
    assert recommended == ["qwen3:8b"]
    assert {m["tag"] for m in body["models"] if m["installed"]} == {"qwen3:4b"}


async def test_only_listed_models_can_be_downloaded(client) -> None:  # type: ignore[no-untyped-def]
    http, _ = client
    response = await http.post("/api/v1/local-ai/pulls", json={"tag": "evil/model:latest"})
    assert response.status_code == 422


async def test_a_download_starts_and_a_second_one_waits(client) -> None:  # type: ignore[no-untyped-def]
    http, manager = client
    release = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/pull":
            await release.wait()
        return ollama_handler(request)

    app = http._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[get_ollama_client] = lambda: OllamaClient(
        "http://127.0.0.1:11434", transport=httpx.MockTransport(slow)
    )
    response = await http.post("/api/v1/local-ai/pulls", json={"tag": "qwen3:8b"})
    assert response.status_code == 202
    again = await http.post("/api/v1/local-ai/pulls", json={"tag": "qwen3:4b"})
    assert again.status_code == 409
    release.set()
    await asyncio.gather(*manager._tasks)
    assert manager.active() is None
    third = await http.post("/api/v1/local-ai/pulls", json={"tag": "qwen3:4b"})
    assert third.status_code == 202
    await asyncio.gather(*manager._tasks)


async def test_download_refused_when_ollama_is_not_running(client) -> None:  # type: ignore[no-untyped-def]
    http, _ = client

    def down(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    app = http._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[get_ollama_client] = lambda: OllamaClient(
        "http://127.0.0.1:11434", transport=httpx.MockTransport(down)
    )
    response = await http.post("/api/v1/local-ai/pulls", json={"tag": "qwen3:8b"})
    assert response.status_code == 503
    report = (await http.get("/api/v1/local-ai")).json()
    assert report["ollama_running"] is False


async def test_a_bad_ollama_address_is_explained_not_a_crash(client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    http, _ = client
    http._transport.app.dependency_overrides.pop(get_ollama_client)  # type: ignore[attr-defined]
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://example.com:11434")
    response = await http.get("/api/v1/local-ai")
    assert response.status_code == 503 and "OLLAMA_BASE_URL" in response.text


async def test_two_clicks_at_once_start_one_download(client) -> None:  # type: ignore[no-untyped-def]
    http, manager = client
    both_asked = asyncio.Barrier(2)

    async def slow(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/version":
            await both_asked.wait()
        if request.url.path == "/api/pull":
            await asyncio.sleep(0.05)
        return ollama_handler(request)

    http._transport.app.dependency_overrides[get_ollama_client] = lambda: OllamaClient(  # type: ignore[attr-defined]
        "http://127.0.0.1:11434", transport=httpx.MockTransport(slow)
    )
    answers = await asyncio.gather(
        *(http.post("/api/v1/local-ai/pulls", json={"tag": t}) for t in ("qwen3:8b", "qwen3:4b"))
    )
    assert sorted(a.status_code for a in answers) == [202, 409]
    await asyncio.gather(*manager._tasks)
