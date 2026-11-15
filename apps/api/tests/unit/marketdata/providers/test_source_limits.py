"""Source limitations are machine-readable and consistent with what the code enforces (M4.1)."""

from __future__ import annotations

from trading_platform.marketdata.enums import MarketDataQuality
from trading_platform.marketdata.providers.limits import (
    ALPACA_BASIC_IEX,
    COINBASE_EXCHANGE_PUBLIC,
    SOURCE_LIMITS,
    YAHOO_YFINANCE,
)
from trading_platform.marketdata.providers.policy import DEFAULT_RULES
from trading_platform.marketdata.subscriptions import SubscriptionBudget


def test_alpaca_basic_limits_are_data_not_prose() -> None:
    limits = ALPACA_BASIC_IEX
    assert (limits.max_live_symbols, limits.history_start) == (30, "2016-01-01")
    assert limits.historical_requests_per_minute == 200
    assert limits.recent_history_restriction_minutes == 15
    assert limits.consolidated is False and "IEX" in limits.coverage


def test_other_source_limits() -> None:
    assert COINBASE_EXCHANGE_PUBLIC.max_candles_per_request == 300
    assert YAHOO_YFINANCE.intraday_history_days == 60
    assert YAHOO_YFINANCE.official is False  # never presented as official BIST data


def test_limits_agree_with_the_policy_quality_and_the_subscription_budget() -> None:
    for provider_id, limits in SOURCE_LIMITS.items():
        assert DEFAULT_RULES[provider_id].quality is limits.quality
    assert YAHOO_YFINANCE.quality is MarketDataQuality.UNOFFICIAL_PERSONAL
    # the app's own ceiling sits below the provider's 30-symbol limit
    assert SubscriptionBudget().app_max < (ALPACA_BASIC_IEX.max_live_symbols or 0)
