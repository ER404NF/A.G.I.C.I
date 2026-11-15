"""M0.39 Retry policy — generic mechanism shared across adapters.

`next_retry_delay` is extracted from `providers/alpaca/websocket.py`
(the first adapter to need this exact backoff schedule, for WebSocket
reconnects) once HTTP retries needed the identical schedule — same
pattern as `rate_limit.py`/`health.py`.

M0.39's other requirements — retry only safe reads automatically, honor
`Retry-After`, never retry auth errors, don't hammer a provider after
403/429 — are the `is_retryable_*`/`parse_retry_after` functions below.
Every REST client (Alpaca, SEC, FRED, BLS, Treasury, ECB, Frankfurter, Coinbase, GDELT, Fed RSS)
now applies this policy through ``data_sources/http.py`` (``ProviderHttp``), together with the rate
limiter, the metrics and the health probe. The news collector keeps its own async loop, which uses
these same functions (``next_retry_delay``, ``is_retryable_status``).
"""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

#: immediate, then +1s, +2s, +4s, +8s (+ jitter).
BACKOFF_SCHEDULE_SECONDS = (0.0, 1.0, 2.0, 4.0, 8.0)

#: Retrying only "safe reads" (M0.39) — methods with no side effects.
SAFE_RETRYABLE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

#: Transient statuses worth retrying automatically.
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})

#: Never retried automatically — retrying won't fix a bad credential, and
#: M0.39 explicitly forbids recursively retrying authentication errors.
AUTH_ERROR_STATUS_CODES = frozenset({401, 403})


def next_retry_delay(attempt: int, *, jitter: Callable[[], float] | None = None) -> float:
    """Delay before retry attempt `attempt` (0-indexed).

    Beyond the last scheduled step, the delay holds at the final (longest)
    value rather than growing unbounded.
    """
    if attempt < 0:
        raise ValueError("attempt must be >= 0")
    base = BACKOFF_SCHEDULE_SECONDS[min(attempt, len(BACKOFF_SCHEDULE_SECONDS) - 1)]
    if base == 0.0:
        return 0.0
    jitter_fn = jitter or (lambda: random.uniform(0, 0.25 * base))  # noqa: S311 - not security-sensitive
    return base + jitter_fn()


def is_retryable_method(method: str) -> bool:
    return method.upper() in SAFE_RETRYABLE_METHODS


def is_retryable_status(status_code: int) -> bool:
    if status_code in AUTH_ERROR_STATUS_CODES:
        return False
    return status_code in RETRYABLE_STATUS_CODES


def parse_retry_after(headers: Mapping[str, str]) -> float | None:
    """Parse a `Retry-After` header: either delta-seconds or an HTTP-date."""
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if raw is None:
        return None
    raw = raw.strip()
    if raw.isdigit():
        return float(raw)
    try:
        target = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if target.tzinfo is None:
        return None
    delta = (target - datetime.now(UTC)).total_seconds()
    return max(0.0, delta)
