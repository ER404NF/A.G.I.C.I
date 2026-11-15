"""Alpaca-specific rate-limit configuration.

The token-bucket mechanism itself is tested generically in
`tests/unit/data_sources/test_rate_limit.py`.
"""

from trading_platform.data_sources.providers.alpaca.rate_limit import (
    ALPACA_SAFE_REQUESTS_PER_MINUTE,
)


def test_alpaca_safe_rate_stays_below_the_published_200_per_minute_limit() -> None:
    assert 0 < ALPACA_SAFE_REQUESTS_PER_MINUTE < 200
