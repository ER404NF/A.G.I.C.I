"""The rate-limit budget shared by every process, against real PostgreSQL (CLOSEOUT 04-05; M4.85).

Several ``SharedRateBudget`` objects over one database stand for several processes: they share
nothing but the tables, exactly like a worker, the API's live runtime and a manual CLI backfill do.
"""

from __future__ import annotations

import asyncio
import time

import pytest
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from trading_platform.marketdata.db_models import ProviderRateBlock, ProviderRateEvent
from trading_platform.marketdata.ratelimit import RequestPriority
from trading_platform.marketdata.shared_ratelimit import (
    APPLICATION_SHARE,
    MIN_WAIT_SECONDS,
    RESERVE_PERCENT,
    SharedRateBudget,
    per_minute_for,
    shared_budget_for,
)

P0 = RequestPriority.ACTIVE_CHART_REPAIR
P1 = RequestPriority.USER_BACKFILL
P2 = RequestPriority.WATCHLIST_LATEST
P3 = RequestPriority.BACKGROUND_COMPLETENESS


def budget(factory: Factory, provider: str = "alpha", per_minute: int = 5, **kw: object):  # type: ignore[no-untyped-def]
    kw.setdefault("window_seconds", 30.0)
    return SharedRateBudget(factory, provider, per_minute, **kw)  # type: ignore[arg-type]


async def event_count(factory: Factory, provider: str = "alpha") -> int:
    async with factory() as session:
        return (
            await session.execute(
                select(func.count())
                .select_from(ProviderRateEvent)
                .where(ProviderRateEvent.provider_id == provider)
            )
        ).scalar_one()


class TestSharing:
    async def test_capacity_is_one_pool_for_every_budget_object(self, factory: Factory) -> None:
        first, second = budget(factory), budget(factory)  # two "processes"
        for _ in range(3):
            assert await first.try_acquire() == 0.0
        for _ in range(2):
            assert await second.try_acquire() == 0.0
        assert await first.try_acquire() > 0 and await second.try_acquire() > 0  # the sixth: nobody
        assert await first.remaining() == 0 == await second.remaining()

    async def test_each_provider_has_its_own_pool(self, factory: Factory) -> None:
        full, other = budget(factory, "alpha", 2), budget(factory, "beta", 2)
        assert await full.try_acquire(2) == 0.0 and await full.try_acquire() > 0
        assert await other.try_acquire(2) == 0.0  # beta never noticed
        assert await other.remaining() == 0 and await event_count(factory, "beta") == 1

    async def test_a_request_costing_more_takes_that_many_slots(self, factory: Factory) -> None:
        shared = budget(factory, per_minute=10)
        assert await shared.try_acquire(4) == 0.0 and await shared.remaining() == 6
        assert await shared.try_acquire(7) > 0  # does not fit; nothing was taken
        assert await shared.remaining() == 6

    async def test_a_refusal_says_how_long_until_the_oldest_request_expires(
        self, factory: Factory
    ) -> None:
        shared = budget(factory, per_minute=1, window_seconds=30.0)
        assert await shared.try_acquire() == 0.0
        wait = await shared.try_acquire()
        assert 28.0 < wait <= 30.0

    async def test_requests_leave_the_window_and_the_table_does_not_grow(
        self, factory: Factory
    ) -> None:
        shared = budget(factory, per_minute=2, window_seconds=0.4)
        assert await shared.try_acquire(2) == 0.0 and await shared.try_acquire() > 0
        await asyncio.sleep(0.5)
        assert await shared.try_acquire() == 0.0  # the window moved on
        assert await event_count(factory) == 1  # and the expired rows were deleted

    async def test_acquire_waits_for_room_and_then_goes_ahead(self, factory: Factory) -> None:
        slept: list[float] = []

        async def record(seconds: float) -> None:
            slept.append(seconds)
            await asyncio.sleep(seconds)

        shared = budget(factory, per_minute=1, window_seconds=0.4, sleep=record)
        await shared.acquire()
        started = time.monotonic()
        await shared.acquire()
        assert time.monotonic() - started >= 0.3 and slept and 0 < slept[0] <= 0.4


class TestPriorities:
    async def test_lower_priorities_leave_room_for_the_ones_above(self, factory: Factory) -> None:
        shared = budget(factory, per_minute=100)
        assert {p: shared.reserve(p) for p in (P0, P1, P2, P3)} == {P0: 0, P1: 5, P2: 15, P3: 30}
        granted = {P0: 0, P1: 0, P2: 0, P3: 0}
        # background work takes what it may, then each priority above it takes its share
        for priority in (P3, P2, P1, P0):
            while await shared.try_acquire(1, priority=priority) == 0.0:
                granted[priority] += 1
        assert granted == {P3: 70, P2: 15, P1: 10, P0: 5}  # 100 slots in all, none lost
        assert await shared.remaining() == 0

    async def test_background_work_can_never_use_the_last_slots(self, factory: Factory) -> None:
        shared = budget(factory, per_minute=10)
        for _ in range(7):
            assert await shared.try_acquire(priority=P3) == 0.0
        assert await shared.try_acquire(priority=P3) > 0  # refused at 7 of 10
        assert await shared.try_acquire(priority=P0) == 0.0  # an active-chart repair still fits

    async def test_a_cost_the_priority_can_never_afford_is_refused_up_front(
        self, factory: Factory
    ) -> None:
        shared = budget(factory, per_minute=10)
        with pytest.raises(ValueError):
            await shared.acquire(8, priority=P3)  # 10 - 3 reserved = 7 at most
        with pytest.raises(ValueError):
            await shared.acquire(0)
        await shared.acquire(10, priority=P0)  # P0 may take the whole window

    def test_the_reserves_are_ordered_by_priority_and_never_the_whole_budget(self) -> None:
        values = [RESERVE_PERCENT[p] for p in (P0, P1, P2, P3)]
        assert values == sorted(values) and values[0] == 0 and max(values) < 100

    async def test_reserves_round_down_to_whole_slots(self, factory: Factory) -> None:
        shared = budget(factory, per_minute=10)  # 0.5, 1.5 and 3.0 slots of reserve
        reserves = [shared.reserve(p) for p in (P0, P1, P2, P3)]
        assert reserves == [0, 0, 1, 3] and all(type(r) is int for r in reserves)

    async def test_a_request_bigger_than_the_whole_window_is_never_granted_and_never_spins(
        self, factory: Factory
    ) -> None:
        shared = budget(factory, per_minute=10)
        assert await shared.try_acquire(11) == MIN_WAIT_SECONDS  # nothing used, still no room
        assert await shared.remaining() == 10

    async def test_a_tiny_budget_still_serves_every_priority(self, factory: Factory) -> None:
        # a reserve rounded UP would have made one slot unusable by anyone below the top priority
        shared = budget(factory, per_minute=1)
        assert [shared.reserve(p) for p in (P0, P1, P2, P3)] == [0, 0, 0, 0]
        await shared.acquire(priority=P3)


class TestBackoffForEveryone:
    async def test_a_429_blocks_every_caller_of_that_provider_only(self, factory: Factory) -> None:
        saw, other = budget(factory), budget(factory)
        unrelated = budget(factory, "beta")
        await saw.note_rate_limited(5.0)
        for who in (saw, other):
            for priority in (P0, P3):
                assert 3.0 < await who.try_acquire(priority=priority) <= 5.0
        assert await unrelated.try_acquire() == 0.0

    async def test_a_shorter_block_never_shortens_a_longer_one(self, factory: Factory) -> None:
        shared = budget(factory)
        await shared.note_rate_limited(10.0)
        await shared.note_rate_limited(1.0)
        assert await shared.try_acquire() > 8.0

    async def test_nothing_is_blocked_by_a_zero_or_negative_wait(self, factory: Factory) -> None:
        shared = budget(factory)
        await shared.note_rate_limited(0)
        await shared.note_rate_limited(-3)
        assert await shared.try_acquire() == 0.0
        async with factory() as session:
            assert (
                await session.execute(select(func.count()).select_from(ProviderRateBlock))
            ).scalar_one() == 0

    async def test_the_block_ends_by_itself(self, factory: Factory) -> None:
        shared = budget(factory)
        await shared.note_rate_limited(0.3)
        assert await shared.try_acquire() > 0
        await asyncio.sleep(0.4)
        assert await shared.try_acquire() == 0.0

    async def test_retry_after_is_honoured(self, factory: Factory) -> None:
        shared = budget(factory)
        await shared.observe_headers({"Retry-After": "7"})
        assert 5.0 < await shared.try_acquire() <= 7.0

    async def test_an_exhausted_quota_waits_for_the_stated_reset(self, factory: Factory) -> None:
        shared = budget(factory)
        await shared.observe_headers(
            {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1000090"},
            wall_clock=lambda: 1_000_000.0,
        )
        assert 80.0 < await shared.try_acquire() <= 90.0

    async def test_retry_after_wins_over_the_quota_headers(self, factory: Factory) -> None:
        shared = budget(factory)
        await shared.observe_headers(
            {"Retry-After": "2", "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1000060"},
            wall_clock=lambda: 1_000_000.0,
        )
        assert 0.5 < await shared.try_acquire() <= 2.0  # the 2 s the provider asked for, not 60

    @pytest.mark.parametrize(
        "headers",
        [
            {},
            {"X-RateLimit-Remaining": "12", "X-RateLimit-Reset": "1000090"},
            {"X-RateLimit-Remaining": "x", "X-RateLimit-Reset": "1000090"},
            {"Retry-After": "soon"},
            {"Retry-After": "0"},
        ],
    )
    async def test_headers_that_ask_for_nothing_block_nothing(
        self, factory: Factory, headers: dict[str, str]
    ) -> None:
        shared = budget(factory)
        await shared.observe_headers(headers, wall_clock=lambda: 1_000_000.0)
        assert await shared.try_acquire() == 0.0


class TestConcurrency:
    async def test_no_window_ever_holds_more_than_the_budget_across_processes(
        self, factory: Factory
    ) -> None:
        window, capacity = 1.0, 5
        pool = [budget(factory, per_minute=capacity, window_seconds=window) for _ in range(3)]
        grants: list[float] = []

        async def take(owner: SharedRateBudget) -> None:
            await owner.acquire()
            grants.append(time.monotonic())

        await asyncio.wait_for(asyncio.gather(*(take(pool[i % 3]) for i in range(12))), timeout=20)
        grants.sort()
        assert len(grants) == 12
        # any capacity + 1 consecutive grants span at least one window (small scheduling slack)
        spans = [grants[i + capacity] - grants[i] for i in range(len(grants) - capacity)]
        assert min(spans) >= window - 0.15, spans


class TestConfiguration:
    def test_the_budget_is_ninety_percent_of_the_documented_limit(self) -> None:
        assert APPLICATION_SHARE == 0.9
        assert per_minute_for("alpaca") == 180  # M4.85: 200 documented, 180 for the application
        assert per_minute_for("coinbase_exchange") == 540  # 600 documented (10 per second)
        assert per_minute_for("yahoo_yfinance") is None  # no limit recorded: nothing to share
        assert per_minute_for("nobody") is None

    async def test_a_provider_without_a_recorded_limit_gets_no_budget(
        self, factory: Factory
    ) -> None:
        assert shared_budget_for("yahoo_yfinance", factory) is None
        made = shared_budget_for("alpaca", factory)
        assert made is not None and made.capacity == 180 and made.provider_id == "alpaca"

    @pytest.mark.parametrize(("per_minute", "window"), [(0, 60.0), (-1, 60.0), (5, 0.0), (5, -1.0)])
    def test_a_budget_that_cannot_work_is_refused(
        self, factory: Factory, per_minute: int, window: float
    ) -> None:
        with pytest.raises(ValueError):
            SharedRateBudget(factory, "alpha", per_minute, window_seconds=window)
