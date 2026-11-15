"""BLS-specific rate-limit configuration (M0.11.2, M0.40).

M0.40's example configuration models BLS as a `sliding_window` limiter
(40 requests/10 seconds, 450/day budget). This adapter approximates that
with the shared token-bucket mechanism (40 tokens, refilling at 40 per 10
seconds) rather than building a separate sliding-window-log
implementation — a token bucket gives an equivalent smoothed rate cap for
this adapter's needs; if BLS's actual behavior later proves stricter than
a token bucket allows, a real sliding-window log can replace this without
changing the adapter's public interface.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from trading_platform.data_sources.rate_limit import TokenBucketRateLimiter

BLS_SAFE_REQUESTS_PER_10_SECONDS = 40
#: Registered v2 allows 500 queries a day (M0.11.2); M0.40 keeps the budget at 450.
BLS_DAILY_REQUEST_BUDGET = 450
#: Unregistered access allows 25 a day (M0.11.2); 20 leaves the same kind of margin.
BLS_UNREGISTERED_DAILY_REQUEST_BUDGET = 20


def build_bls_rate_limiter(*, clock: Callable[[], float] | None = None) -> TokenBucketRateLimiter:
    requests_per_minute = BLS_SAFE_REQUESTS_PER_10_SECONDS * 6  # 10s window -> per-minute rate
    kwargs: dict[str, Any] = {"capacity": BLS_SAFE_REQUESTS_PER_10_SECONDS}
    if clock is not None:
        kwargs["clock"] = clock
    return TokenBucketRateLimiter(requests_per_minute, **kwargs)
