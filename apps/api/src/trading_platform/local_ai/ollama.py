"""A small client for a local Ollama server: its version, its installed models, and a download.

Only a loopback address is accepted, so a model download can never be pointed at another machine.
The progress fields (``status``, ``completed``, ``total``) are Ollama's own ``/api/pull`` stream.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

DEFAULT_URL = "http://127.0.0.1:11434"
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# Ollama checks a finished download without reporting progress, which takes minutes for a large
# model on a slow disk. Silence far beyond that means it hangs, and a hung download would block
# the next.
PULL_TIMEOUT = httpx.Timeout(10.0, read=1800.0)


def ollama_base_url(env: Mapping[str, str] | None = None) -> str:
    """The configured server address; refuses anything that is not this computer."""
    env = os.environ if env is None else env
    raw = (env.get("OLLAMA_BASE_URL") or DEFAULT_URL).strip().rstrip("/")
    parts = urlsplit(raw)
    if parts.scheme != "http" or parts.hostname not in _LOOPBACK or parts.username or parts.query:
        raise ValueError("OLLAMA_BASE_URL must be a plain http address on this computer")
    return raw


class OllamaClient:
    def __init__(self, base_url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._base_url = base_url
        self._transport = transport

    def _client(self, timeout: float | httpx.Timeout) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            transport=self._transport,
            timeout=timeout,
            trust_env=False,  # a proxy setting must not carry this off the computer
        )

    async def version(self) -> str | None:
        try:
            async with self._client(3.0) as client:
                response = await client.get("/api/version")
                response.raise_for_status()
                value = response.json().get("version")
                return str(value) if value else None
        except (httpx.HTTPError, ValueError, AttributeError):  # or: not Ollama's shape
            return None

    async def installed(self) -> list[tuple[str, float]]:
        """``(tag, size in GB)`` for each downloaded model; empty when the server is not there."""
        try:
            async with self._client(5.0) as client:
                response = await client.get("/api/tags")
                response.raise_for_status()
                models = response.json().get("models", [])
        except (httpx.HTTPError, ValueError, AttributeError):  # or: not Ollama's shape
            return []
        return [
            (str(m["name"]), round(float(m.get("size", 0)) / 1024**3, 2))
            for m in models
            if isinstance(m, dict) and m.get("name")
        ]

    async def pull(self, tag: str) -> AsyncIterator[dict[str, Any]]:
        async with (
            self._client(PULL_TIMEOUT) as client,
            client.stream("POST", "/api/pull", json={"model": tag, "stream": True}) as response,
        ):
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ValueError("not a progress object")
                yield event


@dataclass(slots=True)
class PullState:
    tag: str
    status: str = "starting"
    completed: int = 0
    total: int = 0
    done: bool = False
    error: str | None = None

    @property
    def percent(self) -> float | None:
        return round(100 * self.completed / self.total, 1) if self.total else None


@dataclass(slots=True)
class PullManager:
    """Tracks model downloads in memory. One at a time, so a weak computer is not overloaded."""

    states: dict[str, PullState] = field(default_factory=dict)
    _tasks: set[asyncio.Task[None]] = field(default_factory=set)

    def active(self) -> PullState | None:
        return next((s for s in self.states.values() if not s.done), None)

    def start(self, tag: str, client: OllamaClient) -> PullState:
        state = PullState(tag)
        self.states[tag] = state
        task = asyncio.create_task(self._run(state, client))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return state

    async def _run(self, state: PullState, client: OllamaClient) -> None:
        try:
            async for event in client.pull(state.tag):
                state.status = str(event.get("status", state.status))
                if event.get("total"):
                    state.total = int(event["total"])
                    state.completed = int(event.get("completed", 0))
                if event.get("error"):
                    state.error = str(event["error"])
                    return
            state.status = "success"
        except (httpx.HTTPError, TypeError, ValueError) as exc:
            state.error = f"The download stopped: {type(exc).__name__}."
        finally:
            state.done = True
