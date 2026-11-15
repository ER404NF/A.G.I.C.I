"""Bounded retry for provider calls (M4.99).

Only ``retryable`` errors (rate limit, transient) are retried. A 429 waits at least the
provider's ``Retry-After``; other retries back off exponentially. Attempts and the longest wait
are capped so a broken provider can never stall a pipeline forever. ``sleep`` is injected so
tests never really wait.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from trading_platform.marketdata.providers.errors import (
    ProviderError,
    ProviderErrorCategory,
    error_from_exception,
)


async def retry_provider_call[T](
    provider_id: str,
    call: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = 4,
    base_delay_seconds: float = 0.5,
    max_delay_seconds: float = 30.0,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> T:
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    attempt = 0
    while True:
        attempt += 1
        try:
            return await call()
        except asyncio.CancelledError:
            raise
        except Exception as raw:
            error = error_from_exception(provider_id, raw)
            if not error.retryable or attempt >= max_attempts:
                if error is raw:
                    raise
                raise error from raw
            delay = min(base_delay_seconds * (2 ** (attempt - 1)), max_delay_seconds)
            if error.category is ProviderErrorCategory.RATE_LIMIT and error.retry_after_seconds:
                delay = min(max(delay, error.retry_after_seconds), max_delay_seconds)
            await sleep(delay)


__all__ = ["ProviderError", "retry_provider_call"]
