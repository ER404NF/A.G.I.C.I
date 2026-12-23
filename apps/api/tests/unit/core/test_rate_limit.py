"""M1.22: the in-process rate-limiting foundation."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from trading_platform.core.clock import FrozenClock
from trading_platform.core.rate_limit import (
    DEFAULT_LOGIN_RATE_LIMIT_RULE,
    InProcessRateLimiter,
    RateLimitRule,
)

RULE = RateLimitRule(max_attempts=3, window=timedelta(minutes=5))


def _limiter(clock: FrozenClock | None = None) -> tuple[InProcessRateLimiter, FrozenClock]:
    clock = clock or FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    return InProcessRateLimiter(clock), clock


def test_default_login_rate_limit_rule_matches_spec_example() -> None:
    assert DEFAULT_LOGIN_RATE_LIMIT_RULE.max_attempts == 5
    assert DEFAULT_LOGIN_RATE_LIMIT_RULE.window == timedelta(minutes=5)


def test_rate_limit_rule_rejects_non_positive_max_attempts() -> None:
    with pytest.raises(ValueError, match="max_attempts"):
        RateLimitRule(max_attempts=0, window=timedelta(minutes=5))


def test_rate_limit_rule_rejects_non_positive_window() -> None:
    with pytest.raises(ValueError, match="window"):
        RateLimitRule(max_attempts=5, window=timedelta(0))


async def test_allows_attempts_up_to_the_limit() -> None:
    limiter, _ = _limiter()
    for expected_remaining in (2, 1, 0):
        decision = await limiter.check("user@example.com", RULE)
        assert decision.allowed is True
        assert decision.remaining == expected_remaining


async def test_denies_the_attempt_that_exceeds_the_limit() -> None:
    limiter, _ = _limiter()
    for _ in range(3):
        assert (await limiter.check("user@example.com", RULE)).allowed is True

    decision = await limiter.check("user@example.com", RULE)
    assert decision.allowed is False
    assert decision.remaining == 0
    assert decision.retry_after is not None
    assert decision.retry_after > timedelta(0)


async def test_retry_after_reflects_time_left_in_the_window() -> None:
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    limiter, clock = _limiter(clock)
    for _ in range(3):
        await limiter.check("user@example.com", RULE)

    clock.advance(timedelta(minutes=2))
    decision = await limiter.check("user@example.com", RULE)
    assert decision.allowed is False
    assert decision.retry_after == timedelta(minutes=3)


async def test_window_recovers_after_it_fully_elapses() -> None:
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    limiter, clock = _limiter(clock)
    for _ in range(3):
        await limiter.check("user@example.com", RULE)
    assert (await limiter.check("user@example.com", RULE)).allowed is False

    clock.advance(timedelta(minutes=5, seconds=1))
    decision = await limiter.check("user@example.com", RULE)
    assert decision.allowed is True
    assert decision.remaining == 2


async def test_different_keys_are_tracked_independently() -> None:
    limiter, _ = _limiter()
    for _ in range(3):
        await limiter.check("attacker@example.com", RULE)
    assert (await limiter.check("attacker@example.com", RULE)).allowed is False

    decision = await limiter.check("victim@example.com", RULE)
    assert decision.allowed is True
    assert decision.remaining == 2


async def test_a_denial_does_not_itself_consume_another_slot() -> None:
    limiter, _ = _limiter()
    for _ in range(3):
        await limiter.check("user@example.com", RULE)

    await limiter.check("user@example.com", RULE)  # denied
    await limiter.check("user@example.com", RULE)  # denied again

    second_decision = await limiter.check("user@example.com", RULE)
    assert second_decision.allowed is False
    assert second_decision.remaining == 0


async def test_concurrent_checks_never_exceed_the_configured_limit() -> None:
    limiter, _ = _limiter()
    results = await asyncio.gather(*[limiter.check("user@example.com", RULE) for _ in range(20)])
    allowed_count = sum(1 for decision in results if decision.allowed)
    assert allowed_count == 3


async def test_peek_never_consumes_budget_and_reset_forgets_key() -> None:
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC))
    limiter = InProcessRateLimiter(clock)
    rule = RateLimitRule(max_attempts=2, window=timedelta(minutes=5))

    for _ in range(5):  # peeking is free, however often it happens
        assert (await limiter.peek("k", rule)).allowed
    assert (await limiter.peek("k", rule)).remaining == 2

    await limiter.check("k", rule)
    await limiter.check("k", rule)
    blocked = await limiter.peek("k", rule)
    assert not blocked.allowed
    assert blocked.retry_after == timedelta(minutes=5)

    clock.advance(timedelta(minutes=5))
    assert (await limiter.peek("k", rule)).allowed  # window aged out

    await limiter.check("k", rule)
    await limiter.check("k", rule)
    assert not (await limiter.peek("k", rule)).allowed
    await limiter.reset("k")
    assert (await limiter.peek("k", rule)).allowed
    await limiter.reset("never-seen")  # no-op, no error


async def test_keys_whose_attempts_have_all_aged_out_are_forgotten() -> None:
    """A failed login for each new email must not grow the table for as long as the process runs."""

    limiter, clock = _limiter()
    for number in range(50):
        await limiter.check(f"login:acct:probe{number}@example.com", RULE)
    assert len(limiter._attempts) == 50

    clock.advance(RULE.window + timedelta(minutes=2))
    await limiter.check("login:acct:fresh@example.com", RULE)  # the sweep runs inside a check
    assert set(limiter._attempts) == {"login:acct:fresh@example.com"}
    assert set(limiter._expires) == set(limiter._attempts)

    # a forgotten key answers as an aged-out one does: allowed, with a full budget
    again = await limiter.check("login:acct:probe0@example.com", RULE)
    assert again.allowed is True and again.remaining == RULE.max_attempts - 1


async def test_a_key_still_inside_its_window_survives_the_sweep() -> None:
    limiter, clock = _limiter()
    for _ in range(RULE.max_attempts):
        await limiter.check("busy", RULE)

    clock.advance(timedelta(minutes=4))  # past the sweep interval, inside the 5-minute window
    await limiter.check("someone-else", RULE)

    blocked = await limiter.check("busy", RULE)
    assert blocked.allowed is False
    assert blocked.retry_after == timedelta(minutes=1)


async def test_reset_leaves_nothing_behind_for_the_sweep() -> None:
    limiter, _ = _limiter()
    await limiter.check("k", RULE)
    await limiter.reset("k")
    assert "k" not in limiter._attempts and "k" not in limiter._expires


async def test_a_shorter_rule_never_shortens_the_cleanup_window_for_an_existing_key() -> None:
    limiter, clock = _limiter()
    long_rule = RateLimitRule(max_attempts=1, window=timedelta(hours=1))
    short_rule = RateLimitRule(max_attempts=5, window=timedelta(minutes=1))

    await limiter.check("mixed", long_rule)
    await limiter.check("mixed", short_rule)
    clock.advance(timedelta(minutes=2))
    await limiter.check("sweep-trigger", RULE)

    assert "mixed" in limiter._attempts
    assert (await limiter.peek("mixed", long_rule)).allowed is False
