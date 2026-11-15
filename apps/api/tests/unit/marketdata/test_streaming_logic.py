"""Rate limits, subscription budget, sequence tracking, request planning (M4.16-M4.22, M4.85-86)."""

from __future__ import annotations

import asyncio

import pytest

from trading_platform.marketdata.chunking import (
    backoff_delay,
    plan_chunks,
    repair_status_for_window,
)
from trading_platform.marketdata.enums import GapStatus
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.ratelimit import RateLimitBudget, RequestPriority
from trading_platform.marketdata.sequence import SequenceTracker, SequenceVerdict
from trading_platform.marketdata.subscriptions import StreamPriority, SubscriptionBudget

S = NS_PER_SECOND


# -- rate limit -------------------------------------------------------------------------------
class FakeTime:
    """A clock whose sleep advances it, so nothing ever really waits."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []
        self.frozen = False  # while frozen, sleeping only yields (lets every waiter register)

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        if not self.frozen:
            self.sleeps.append(seconds)
            self.now += seconds
        await asyncio.sleep(0)


def _budget(per_minute: int, fake: FakeTime) -> RateLimitBudget:
    return RateLimitBudget(per_minute, clock=fake.clock, sleep=fake.sleep)


async def test_requests_within_the_budget_do_not_wait() -> None:
    fake = FakeTime()
    budget = _budget(5, fake)
    for _ in range(5):
        await budget.acquire()
    assert fake.sleeps == [] and budget.remaining() == 0


async def test_the_next_request_waits_for_the_oldest_to_leave_the_window() -> None:
    fake = FakeTime()
    budget = _budget(2, fake)
    await budget.acquire()
    fake.now += 10
    await budget.acquire()
    await budget.acquire()  # must wait until the first (at t0) is 60s old
    assert fake.now == pytest.approx(1060.0, abs=0.06)
    assert budget.remaining() == 0


async def test_a_429_backs_everyone_off_together() -> None:
    fake = FakeTime()
    budget = _budget(100, fake)
    budget.observe_headers({"Retry-After": "7"})
    await budget.acquire()
    assert fake.now == pytest.approx(1007.0, abs=0.06)
    budget.penalize(0)  # a non-positive penalty changes nothing
    budget.penalize(3)
    budget.penalize(1)  # never shortens an existing block
    await budget.acquire()
    assert fake.now == pytest.approx(1010.0, abs=0.06)


async def test_a_429_told_through_the_shared_interface_backs_everyone_off() -> None:
    fake = FakeTime()
    budget = _budget(100, fake)
    await budget.note_rate_limited(4)  # what run_backfill calls on any budget (M4.85)
    await budget.acquire()
    assert fake.now == pytest.approx(1004.0, abs=0.06)


async def test_an_exhausted_rate_limit_header_waits_for_its_reset() -> None:
    fake = FakeTime()
    budget = _budget(100, fake)
    budget.observe_headers(
        {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "5000"}, wall_clock=lambda: 4990.0
    )
    await budget.acquire()
    assert fake.now == pytest.approx(1010.0, abs=0.06)
    budget.observe_headers({"X-RateLimit-Remaining": "50", "X-RateLimit-Reset": "9999"})
    budget.observe_headers({"X-RateLimit-Remaining": "junk"})  # ignored, never raises
    budget.observe_headers({})


async def test_higher_priority_waiters_go_first() -> None:
    fake = FakeTime()
    budget = _budget(1, fake)
    await budget.acquire()  # the window is now full
    order: list[str] = []

    async def worker(name: str, priority: RequestPriority) -> None:
        await budget.acquire(priority=priority)
        order.append(name)

    fake.frozen = True
    tasks = [
        asyncio.create_task(worker("background", RequestPriority.BACKGROUND_COMPLETENESS)),
        asyncio.create_task(worker("watchlist", RequestPriority.WATCHLIST_LATEST)),
        asyncio.create_task(worker("repair", RequestPriority.ACTIVE_CHART_REPAIR)),
    ]
    fake.frozen = True
    fake.now += 0  # nothing has expired yet
    for _ in range(5):  # let all three register as waiting before any time passes
        await asyncio.sleep(0)
    fake.frozen = False
    await asyncio.gather(*tasks)
    assert order == ["repair", "watchlist", "background"]


async def test_cost_is_validated() -> None:
    budget = _budget(3, FakeTime())
    for bad in (0, 4):
        with pytest.raises(ValueError):
            await budget.acquire(bad)
    with pytest.raises(ValueError):
        RateLimitBudget(0)


# -- subscriptions ----------------------------------------------------------------------------
P = StreamPriority


def test_the_ceiling_keeps_a_safety_margin_and_overflow_becomes_snapshot_only() -> None:
    budget = SubscriptionBudget(provider_max=30, app_max=28)
    plan = budget.apply((f"S{i:02d}", P.BACKGROUND_WATCHLIST) for i in range(40))
    assert len(plan.streamed) == 28 and len(plan.snapshot_only) == 12
    assert plan.to_subscribe == plan.streamed and plan.to_unsubscribe == frozenset()
    with pytest.raises(ValueError):
        SubscriptionBudget(provider_max=30, app_max=31)


def test_an_active_chart_evicts_the_lowest_priority_stream() -> None:
    budget = SubscriptionBudget(provider_max=30, app_max=3)
    first = budget.apply(
        [("A", P.VISIBLE_WATCHLIST), ("B", P.VISIBLE_WATCHLIST), ("C", P.BACKGROUND_WATCHLIST)]
    )
    budget.commit(first)
    assert first.streamed == {"A", "B", "C"}
    second = budget.apply([("CHART", P.ACTIVE_CHART)])
    assert second.streamed == {"CHART", "A", "B"}  # C, the background row, lost its stream
    assert second.to_subscribe == {"CHART"} and second.to_unsubscribe == {"C"}
    assert second.snapshot_only == ("C",)  # still refreshed, just not streamed


def test_priority_beats_request_order_and_a_symbol_keeps_its_best_priority() -> None:
    budget = SubscriptionBudget(app_max=2)
    budget.want("late-chart", P.BACKGROUND_WATCHLIST)
    budget.want("a", P.VISIBLE_WATCHLIST)
    budget.want("b", P.VISIBLE_WATCHLIST)
    budget.want("late-chart", P.ACTIVE_CHART)  # upgraded
    budget.want("late-chart", P.BACKGROUND_WATCHLIST)  # a downgrade request is ignored
    assert budget.plan().streamed == {"late-chart", "a"}


def test_release_and_replace_all_recompute_a_minimal_diff() -> None:
    budget = SubscriptionBudget(app_max=2)
    budget.commit(
        budget.apply(
            [("a", P.VISIBLE_WATCHLIST), ("b", P.VISIBLE_WATCHLIST), ("c", P.VISIBLE_WATCHLIST)]
        )
    )
    budget.release("a")
    plan = budget.plan()
    assert (
        plan.streamed == {"b", "c"} and plan.to_subscribe == {"c"} and plan.to_unsubscribe == {"a"}
    )
    budget.commit(plan)
    budget.replace_all({"c": P.ACTIVE_CHART, "d": P.VISIBLE_WATCHLIST})
    plan = budget.plan()
    assert (
        plan.streamed == {"c", "d"} and plan.to_unsubscribe == {"b"} and plan.to_subscribe == {"d"}
    )
    assert budget.plan().snapshot_only == ()


# -- sequence ---------------------------------------------------------------------------------
def test_sequence_verdicts() -> None:
    tracker = SequenceTracker()
    assert tracker.observe("BTC-USD", 100).verdict is SequenceVerdict.FIRST
    assert tracker.observe("BTC-USD", 101).verdict is SequenceVerdict.CONTIGUOUS
    gap = tracker.observe("BTC-USD", 105)
    assert gap.verdict is SequenceVerdict.GAP and (gap.missing_from, gap.missing_to) == (102, 104)
    assert gap.missing_count == 3
    assert tracker.observe("BTC-USD", 105).verdict is SequenceVerdict.DUPLICATE_OR_OUT_OF_ORDER
    late = tracker.observe("BTC-USD", 103)
    assert late.verdict is SequenceVerdict.DUPLICATE_OR_OUT_OF_ORDER and late.missing_count == 0
    assert tracker.observe("BTC-USD", 106).verdict is SequenceVerdict.CONTIGUOUS  # mark held


def test_products_are_tracked_independently_and_a_reconnect_resets() -> None:
    tracker = SequenceTracker()
    tracker.observe("BTC-USD", 10)
    assert tracker.observe("ETH-USD", 500).verdict is SequenceVerdict.FIRST
    assert tracker.observe("ETH-USD", 501).verdict is SequenceVerdict.CONTIGUOUS
    tracker.reset("BTC-USD")
    assert tracker.observe("BTC-USD", 9000).verdict is SequenceVerdict.FIRST
    tracker.reset()
    assert tracker.observe("ETH-USD", 1).verdict is SequenceVerdict.FIRST


# -- chunking / backoff / repair window -------------------------------------------------------
def test_chunks_respect_the_provider_limit_and_cover_the_range_exactly() -> None:
    minute = 60 * S
    chunks = plan_chunks(0, 700 * minute, 60, 300)
    assert [(c.start_ns // minute, c.end_ns // minute) for c in chunks] == [
        (0, 300),
        (300, 600),
        (600, 700),
    ]
    assert all((c.end_ns - c.start_ns) // minute <= 300 for c in chunks)
    other = plan_chunks(0, 700 * minute, 60, 1000)  # another provider's limit
    assert len(other) == 1


def test_chunks_align_to_the_timeframe_and_can_overlap_for_boundary_safety() -> None:
    minute = 60 * S
    chunks = plan_chunks(90 * S, 10 * minute + 5 * S, 60, 5)
    assert chunks[0].start_ns == 60 * S and chunks[-1].end_ns == 11 * minute  # aligned outward
    overlapped = plan_chunks(0, 20 * minute, 60, 10, overlap_candles=2)
    assert [(c.start_ns // minute, c.end_ns // minute) for c in overlapped] == [
        (0, 10),
        (8, 18),
        (16, 20),
    ]
    assert plan_chunks(5, 5, 60, 300) == [] and plan_chunks(9, 5, 60, 300) == []
    for bad in ((0, 60 * S, 0, 5), (0, 60 * S, 60, 0)):
        with pytest.raises(ValueError):
            plan_chunks(*bad)
    with pytest.raises(ValueError):
        plan_chunks(0, 60 * S, 60, 5, overlap_candles=5)


def test_reconnect_backoff_grows_is_capped_and_is_jittered() -> None:
    top = [backoff_delay(n, rng=lambda: 1.0) for n in range(1, 9)]
    assert top == [1, 2, 4, 8, 16, 32, 60, 60]
    assert backoff_delay(5, rng=lambda: 0.0) == 0.0  # full jitter can be immediate
    assert 0 <= backoff_delay(3) <= 4
    with pytest.raises(ValueError):
        backoff_delay(0)


def test_a_gap_in_the_providers_recent_window_waits_instead_of_being_fabricated() -> None:
    now = 1_000_000 * S
    recent_end = now - 5 * 60 * S
    old_end = now - 20 * 60 * S
    assert (
        repair_status_for_window(recent_end, now, recent_restriction_minutes=15)
        is GapStatus.WAITING_PROVIDER_WINDOW
    )
    assert repair_status_for_window(old_end, now, recent_restriction_minutes=15) is GapStatus.OPEN
