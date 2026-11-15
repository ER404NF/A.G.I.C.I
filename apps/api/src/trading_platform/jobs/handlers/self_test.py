"""``system.self_test`` (M1.15.4) — proves API -> queue -> worker -> result.

Payload ``{"message": "hello-worker"}``; result
``{"echo": "hello-worker", "worker_id": "..."}``.

``delay_seconds`` (optional, clamped to ``MAX_DELAY_SECONDS``) is a test
hook so the graceful-shutdown / lease behaviour (M1.40, M1.44) can be
exercised against a handler that is genuinely in flight. The public API
route never sets it.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from trading_platform.jobs.handlers import JobContext

MAX_DELAY_SECONDS = 60.0


async def handle(context: JobContext) -> dict[str, Any]:
    message = context.payload.get("message")
    if not isinstance(message, str):
        raise ValueError("system.self_test payload requires a string 'message'")

    raw_delay = context.payload.get("delay_seconds", 0)
    delay = (
        min(max(float(raw_delay), 0.0), MAX_DELAY_SECONDS)
        if isinstance(raw_delay, int | float) and not isinstance(raw_delay, bool)
        else 0.0
    )
    if delay:
        await asyncio.sleep(delay)

    return {"echo": message, "worker_id": context.worker_id}
