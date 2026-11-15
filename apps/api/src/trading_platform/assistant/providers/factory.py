"""The one place that turns configuration into a provider (M10.3, M10.55, M10.58).

Only the configured provider is ever built. There is no fallback chain here: switching to another
model or vendor is a decision the owner makes in configuration, never something this code does
when a call fails (M10.58: "must not silently switch to an unapproved model/provider").
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx

from trading_platform.assistant.providers import fake, nvidia_nim
from trading_platform.assistant.providers.base import LLMProvider
from trading_platform.core.config import Settings


def build_provider(
    settings: Settings, client: httpx.AsyncClient, *, model: str | None = None
) -> LLMProvider:
    ai = settings.ai
    if ai.provider == "fake":
        return fake.ScriptedProvider()
    return nvidia_nim.NvidiaNimProvider(
        client,
        base_url=ai.base_url,
        api_key=ai.api_key.get_secret_value() if ai.api_key is not None else None,
        model=model or ai.model,
        request_timeout_seconds=ai.request_timeout_seconds,
    )


@asynccontextmanager
async def open_provider(
    settings: Settings, *, model: str | None = None
) -> AsyncIterator[LLMProvider]:
    """A provider with its own HTTP client, closed when the turn that used it ends."""

    async with httpx.AsyncClient() as client:
        yield build_provider(settings, client, model=model)
