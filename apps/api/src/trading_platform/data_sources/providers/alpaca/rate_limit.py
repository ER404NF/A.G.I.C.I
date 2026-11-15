"""Alpaca-specific rate-limit configuration.

Source: spec/milestones/M00.md M0.40. Alpaca Basic publishes 200
historical requests/minute; M0.40's example configuration keeps a safety
margin below the published limit:

    alpaca_iex:
      type: token_bucket
      requests_per_minute: 180   # keep safety margin below published 200

The token-bucket mechanism itself is shared across providers; see
`trading_platform.data_sources.rate_limit`.
"""

from __future__ import annotations

from trading_platform.data_sources.rate_limit import TokenBucketRateLimiter

ALPACA_SAFE_REQUESTS_PER_MINUTE = 180

__all__ = ["ALPACA_SAFE_REQUESTS_PER_MINUTE", "TokenBucketRateLimiter"]
