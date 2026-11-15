"""M1.42: the generic, explicit-policy-only retry helper."""

import random

import pytest

from trading_platform.core.retry import RetryPolicy, retry

BASIC_POLICY = RetryPolicy(
    max_attempts=3,
    base_delay_seconds=1.0,
    max_delay_seconds=10.0,
    retryable_exceptions=(ConnectionError,),
    jitter=False,
)


def test_retry_policy_rejects_non_positive_max_attempts() -> None:
    with pytest.raises(ValueError, match="max_attempts"):
        RetryPolicy(
            max_attempts=0,
            base_delay_seconds=1.0,
            max_delay_seconds=5.0,
            retryable_exceptions=(ConnectionError,),
        )


def test_retry_policy_rejects_non_positive_base_delay() -> None:
    with pytest.raises(ValueError, match="base_delay_seconds"):
        RetryPolicy(
            max_attempts=3,
            base_delay_seconds=0,
            max_delay_seconds=5.0,
            retryable_exceptions=(ConnectionError,),
        )


def test_retry_policy_rejects_max_delay_below_base_delay() -> None:
    with pytest.raises(ValueError, match="max_delay_seconds"):
        RetryPolicy(
            max_attempts=3,
            base_delay_seconds=5.0,
            max_delay_seconds=1.0,
            retryable_exceptions=(ConnectionError,),
        )


def test_retry_policy_rejects_empty_retryable_exceptions() -> None:
    with pytest.raises(ValueError, match="explicit and non-empty"):
        RetryPolicy(
            max_attempts=3,
            base_delay_seconds=1.0,
            max_delay_seconds=5.0,
            retryable_exceptions=(),
        )


def test_delay_for_attempt_is_exponential_without_jitter() -> None:
    policy = RetryPolicy(
        max_attempts=5,
        base_delay_seconds=1.0,
        max_delay_seconds=100.0,
        retryable_exceptions=(ConnectionError,),
        jitter=False,
    )
    assert policy.delay_for_attempt(1) == 1.0
    assert policy.delay_for_attempt(2) == 2.0
    assert policy.delay_for_attempt(3) == 4.0
    assert policy.delay_for_attempt(4) == 8.0


def test_delay_for_attempt_is_capped_at_max_delay() -> None:
    policy = RetryPolicy(
        max_attempts=10,
        base_delay_seconds=1.0,
        max_delay_seconds=5.0,
        retryable_exceptions=(ConnectionError,),
        jitter=False,
    )
    assert policy.delay_for_attempt(10) == 5.0


def test_delay_for_attempt_with_jitter_is_bounded() -> None:
    policy = RetryPolicy(
        max_attempts=5,
        base_delay_seconds=1.0,
        max_delay_seconds=10.0,
        retryable_exceptions=(ConnectionError,),
        jitter=True,
    )
    rng = random.Random(42)
    for attempt in range(1, 5):
        delay = policy.delay_for_attempt(attempt, rng=rng)
        assert 0 <= delay <= min(1.0 * 2 ** (attempt - 1), 10.0)


async def test_retry_succeeds_on_first_attempt_without_sleeping() -> None:
    calls = []

    async def sleep_spy(delay: float) -> None:
        calls.append(delay)

    async def operation() -> str:
        return "ok"

    result = await retry(operation, BASIC_POLICY, sleep=sleep_spy)
    assert result == "ok"
    assert calls == []


async def test_retry_retries_then_succeeds() -> None:
    attempts = {"count": 0}
    sleeps: list[float] = []

    async def sleep_spy(delay: float) -> None:
        sleeps.append(delay)

    async def flaky_operation() -> str:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise ConnectionError("transient")
        return "succeeded"

    result = await retry(flaky_operation, BASIC_POLICY, sleep=sleep_spy)
    assert result == "succeeded"
    assert attempts["count"] == 3
    assert len(sleeps) == 2  # slept before attempt 2 and attempt 3


async def test_retry_gives_up_after_max_attempts_and_reraises() -> None:
    async def always_fails() -> None:
        raise ConnectionError("still down")

    async def no_op_sleep(delay: float) -> None:
        return None

    with pytest.raises(ConnectionError, match="still down"):
        await retry(always_fails, BASIC_POLICY, sleep=no_op_sleep)


async def test_retry_never_retries_a_non_retryable_exception() -> None:
    calls = {"count": 0}

    async def sleep_spy(delay: float) -> None:
        raise AssertionError("must not sleep for a non-retryable exception")

    async def raises_value_error() -> None:
        calls["count"] += 1
        raise ValueError("not retryable under this policy")

    with pytest.raises(ValueError, match="not retryable"):
        await retry(raises_value_error, BASIC_POLICY, sleep=sleep_spy)
    assert calls["count"] == 1
