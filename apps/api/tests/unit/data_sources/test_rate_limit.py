from datetime import UTC, datetime, timedelta

import pytest

from trading_platform.data_sources.rate_limit import (
    DailyRequestBudget,
    QuotaExhausted,
    TokenBucketRateLimiter,
)


class FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_bucket_starts_full_and_allows_burst_up_to_capacity() -> None:
    clock = FakeClock()
    limiter = TokenBucketRateLimiter(60, clock=clock)  # 60/min = 1/sec, capacity 60
    for _ in range(60):
        assert limiter.try_acquire() is True
    assert limiter.try_acquire() is False


def test_bucket_refills_over_time() -> None:
    clock = FakeClock()
    limiter = TokenBucketRateLimiter(60, clock=clock)
    for _ in range(60):
        limiter.try_acquire()
    assert limiter.try_acquire() is False

    clock.advance(1.0)  # 1 second at 1 token/sec => 1 new token
    assert limiter.try_acquire() is True
    assert limiter.try_acquire() is False


def test_seconds_until_available_reports_zero_when_tokens_available() -> None:
    clock = FakeClock()
    limiter = TokenBucketRateLimiter(60, clock=clock)
    assert limiter.seconds_until_available() == 0.0


def test_seconds_until_available_reports_wait_when_exhausted() -> None:
    clock = FakeClock()
    limiter = TokenBucketRateLimiter(60, clock=clock)
    for _ in range(60):
        limiter.try_acquire()
    # exhausted; rate is 1 token/sec, need 1 token => 1 second
    assert limiter.seconds_until_available() == 1.0


def test_available_reports_the_tokens_that_could_be_taken_now() -> None:
    clock = FakeClock()
    limiter = TokenBucketRateLimiter(60, capacity=10, clock=clock)
    assert limiter.available() == 10
    limiter.try_acquire(cost=4)
    assert limiter.available() == 6
    clock.advance(2.0)  # 1 token a second
    assert limiter.available() == 8
    clock.advance(1000.0)
    assert limiter.available() == 10  # never above capacity


class WallClock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now


def test_a_daily_budget_allows_exactly_its_limit_then_refuses() -> None:
    clock = WallClock(datetime(2026, 11, 3, 9, 0, tzinfo=UTC))
    budget = DailyRequestBudget(3, provider="bls", now=clock)
    assert [budget.try_spend() for _ in range(5)] == [True, True, True, False, False]
    assert budget.remaining() == 0


def test_a_daily_budget_resets_at_the_next_utc_midnight() -> None:
    clock = WallClock(datetime(2026, 11, 3, 23, 59, tzinfo=UTC))
    budget = DailyRequestBudget(1, now=clock)
    assert budget.try_spend() is True and budget.try_spend() is False
    assert budget.resets_at() == datetime(2026, 11, 4, 0, 0, tzinfo=UTC)
    clock.now += timedelta(minutes=2)  # now 00:01 on the 4th
    assert budget.remaining() == 1 and budget.try_spend() is True


def test_a_cost_larger_than_what_is_left_is_refused_and_spends_nothing() -> None:
    budget = DailyRequestBudget(5, now=WallClock(datetime(2026, 11, 3, tzinfo=UTC)))
    assert budget.try_spend(3) is True
    assert budget.try_spend(3) is False
    assert budget.remaining() == 2


def test_a_daily_budget_must_be_positive() -> None:
    with pytest.raises(ValueError, match="limit"):
        DailyRequestBudget(0)


def test_quota_exhausted_names_the_provider_and_the_reset() -> None:
    resets = datetime(2026, 11, 4, tzinfo=UTC)
    error = QuotaExhausted("bls", resets)
    assert error.provider == "bls" and error.resets_at == resets
    assert "bls" in str(error) and "2026-11-04" in str(error)
