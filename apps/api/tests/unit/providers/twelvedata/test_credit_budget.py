import pytest

from trading_platform.data_sources.providers.twelvedata.credit_budget import (
    TwelveDataCreditBudget,
)


def test_rejects_reserve_greater_than_or_equal_to_daily_credits() -> None:
    with pytest.raises(ValueError, match="reserve_daily_credits"):
        TwelveDataCreditBudget(credits_per_day=100, reserve_daily_credits=100)


def test_status_is_up_while_above_reserve_threshold() -> None:
    budget = TwelveDataCreditBudget(
        credits_per_day=800, reserve_daily_credits=80, clock=lambda: 0.0
    )
    assert budget.status == "UP"


def test_status_becomes_degraded_quota_once_below_reserve_threshold() -> None:
    budget = TwelveDataCreditBudget(
        credits_per_minute=1000,  # avoid the per-minute limiter interfering with this test
        credits_per_day=100,
        reserve_daily_credits=90,
        clock=lambda: 0.0,
    )
    assert budget.try_spend(15) is True
    assert budget.remaining_daily_credits == 85
    assert budget.status == "DEGRADED_QUOTA"


def test_noncritical_spend_is_refused_once_degraded() -> None:
    budget = TwelveDataCreditBudget(
        credits_per_minute=1000, credits_per_day=100, reserve_daily_credits=90, clock=lambda: 0.0
    )
    budget.try_spend(15)  # drop to 85, below the reserve of 90
    assert budget.try_spend(1, critical=False) is False
    assert budget.remaining_daily_credits == 85  # refused spend must not deduct anything


def test_critical_spend_is_still_allowed_once_degraded() -> None:
    budget = TwelveDataCreditBudget(
        credits_per_minute=1000, credits_per_day=100, reserve_daily_credits=90, clock=lambda: 0.0
    )
    budget.try_spend(15)  # drop to 85, below the reserve of 90
    assert budget.try_spend(1, critical=True) is True
    assert budget.remaining_daily_credits == 84


def test_per_minute_limiter_caps_bursts_independent_of_daily_budget() -> None:
    budget = TwelveDataCreditBudget(
        credits_per_minute=8, credits_per_day=800, reserve_daily_credits=80, clock=lambda: 0.0
    )
    for _ in range(8):
        assert budget.try_spend(1) is True
    assert budget.try_spend(1) is False  # per-minute credits exhausted, even though daily is fine
    assert budget.remaining_daily_credits == 792
