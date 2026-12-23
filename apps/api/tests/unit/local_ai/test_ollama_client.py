"""The Ollama client and the download tracker, against a fake local server (no network)."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from trading_platform.local_ai.ollama import OllamaClient, PullManager, ollama_base_url


def make_client(handler: httpx.MockTransport) -> OllamaClient:
    return OllamaClient("http://127.0.0.1:11434", transport=handler)


def test_only_this_computer_is_accepted_as_the_server() -> None:
    assert ollama_base_url({}) == "http://127.0.0.1:11434"
    assert ollama_base_url({"OLLAMA_BASE_URL": "http://localhost:9999/"}) == "http://localhost:9999"
    for bad in ("http://example.com:11434", "https://127.0.0.1:11434", "http://user@127.0.0.1"):
        with pytest.raises(ValueError):
            ollama_base_url({"OLLAMA_BASE_URL": bad})


async def test_version_and_installed_models() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.22"})
        return httpx.Response(200, json={"models": [{"name": "qwen3:8b", "size": 5_000_000_000}]})

    client = make_client(httpx.MockTransport(handler))
    assert await client.version() == "0.40.22"
    assert await client.installed() == [("qwen3:8b", 4.66)]


async def test_a_server_that_is_not_there_reads_as_absent() -> None:
    def handler(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = make_client(httpx.MockTransport(handler))
    assert await client.version() is None
    assert await client.installed() == []


async def test_pull_tracks_progress_to_success() -> None:
    lines = [
        {"status": "pulling manifest"},
        {"status": "pulling abc", "total": 1000, "completed": 250},
        {"status": "pulling abc", "total": 1000, "completed": 1000},
        {"status": "success"},
    ]
    body = "\n".join(json.dumps(x) for x in lines).encode()
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, content=body)

    manager = PullManager()
    state = manager.start("qwen3:8b", make_client(httpx.MockTransport(handler)))
    assert manager.active() is state
    await asyncio.wait_for(asyncio.gather(*manager._tasks), 5)
    assert seen == [{"model": "qwen3:8b", "stream": True}]
    assert state.done and state.error is None
    assert state.status == "success" and state.percent == 100.0
    assert manager.active() is None


async def test_a_pull_error_is_recorded_not_raised() -> None:
    body = json.dumps({"error": "pull model manifest: file does not exist"}).encode()
    manager = PullManager()
    state = manager.start(
        "qwen3:8b", make_client(httpx.MockTransport(lambda _r: httpx.Response(200, content=body)))
    )
    await asyncio.wait_for(asyncio.gather(*manager._tasks), 5)
    assert state.done and state.error == "pull model manifest: file does not exist"


async def test_a_dropped_connection_ends_the_pull_with_a_message() -> None:
    def handler(_r: httpx.Request) -> httpx.Response:
        raise httpx.ReadError("reset")

    manager = PullManager()
    state = manager.start("qwen3:8b", make_client(httpx.MockTransport(handler)))
    await asyncio.wait_for(asyncio.gather(*manager._tasks), 5)
    assert state.done and state.error is not None and "stopped" in state.error


async def test_another_program_on_the_port_is_not_ollama() -> None:
    client = make_client(httpx.MockTransport(lambda _r: httpx.Response(200, json=["hello"])))
    assert await client.version() is None and await client.installed() == []


async def test_a_nonsense_progress_line_ends_the_pull_with_a_message() -> None:
    for body in (b"[1, 2]", b'{"total": [1]}'):
        manager = PullManager()
        reply = httpx.Response(200, content=body)
        state = manager.start(
            "qwen3:8b", make_client(httpx.MockTransport(lambda _r, reply=reply: reply))
        )
        await asyncio.wait_for(asyncio.gather(*manager._tasks), 5)
        assert state.done and state.error is not None


def test_a_proxy_setting_never_carries_the_request_off_this_computer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:3128")
    monkeypatch.delenv("NO_PROXY", raising=False)
    client = OllamaClient("http://127.0.0.1:11434")._client(1.0)
    url = httpx.URL("http://127.0.0.1:11434/api/version")
    assert client._transport_for_url(url) is client._transport
    assert client.timeout.read == 1.0
