"""The agent-browser seam and the agent status route."""

from __future__ import annotations

import pytest

from trading_platform.api.routes.agent_status import apply_chat_limit
from trading_platform.assistant.limits import RunLimiter
from trading_platform.browsers import (
    BrowserHandle,
    BrowserLimitReached,
    BrowserPool,
    BrowserUnavailable,
    NoBrowserEngine,
)
from trading_platform.local_ai.hardware import Hardware

FATHER = Hardware(8.0, "cpu", 8, "gpu", 8.0, False, 200.0, "models")


class FakeEngine:
    name = "fake"

    def __init__(self) -> None:
        self.closed: list[str] = []
        self._next = 0

    async def available(self) -> bool:
        return True

    async def open(self, label: str) -> BrowserHandle:
        self._next += 1
        return BrowserHandle(f"b{self._next}", label)

    async def close(self, browser_id: str) -> None:
        self.closed.append(browser_id)


async def test_with_no_engine_nothing_can_be_opened() -> None:
    pool = BrowserPool(NoBrowserEngine(), lambda: 3)
    assert await pool.port.available() is False
    with pytest.raises(BrowserUnavailable):
        await pool.open("research")
    assert pool.open_count == 0


async def test_the_pool_stops_at_its_limit_and_frees_a_place_on_close() -> None:
    engine = FakeEngine()
    pool = BrowserPool(engine, lambda: 1)
    first = await pool.open("a")
    with pytest.raises(BrowserLimitReached) as refused:
        await pool.open("b")
    assert refused.value.limit == 1 and engine.closed == []
    await pool.close(first.browser_id)
    await pool.close(first.browser_id)  # closing twice is harmless
    assert engine.closed == [first.browser_id] and pool.open_count == 0
    assert (await pool.open("b")).label == "b"


async def test_the_limit_is_read_each_time() -> None:
    limit = {"n": 1}
    pool = BrowserPool(FakeEngine(), lambda: limit["n"])
    await pool.open("a")
    limit["n"] = 2
    await pool.open("b")
    assert pool.open_count == 2


def test_the_chat_limit_follows_the_computer() -> None:
    limiter = RunLimiter()
    assert apply_chat_limit(limiter, FATHER) == 3 and limiter.max_concurrent == 3
    tiny = Hardware(2.0, "cpu", 2, None, None, False, 50.0, "models")
    assert apply_chat_limit(limiter, tiny) == 1 and limiter.max_concurrent == 1
