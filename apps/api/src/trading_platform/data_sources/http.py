"""The one place a provider adapter touches the network: retry, rate limit, metrics, health.

Source: spec/milestones/M00.md M0.37 (health), M0.39 (retry), M0.40 (rate-limit coordinator), M0.47
(metrics). Every REST adapter holds a ``ProviderHttp`` instead of a bare ``httpx.Client``, so the
rules are enforced in one tested module instead of ten copies:

* **Rate limit first** (M0.40): a request waits for the provider's limiter before it is sent, and a
  retry waits again, so retries cannot burst past the limit.
* **Retry only safe reads** (M0.39): GET/HEAD/OPTIONS, or a POST the adapter declares to be a
  read (``safe_read=True``, BLS's timeseries query). The schedule is the M0.39 one (immediate, +1,
  +2, +4, +8 s plus jitter). ``Retry-After`` is honoured, capped so a hostile header cannot park a
  worker.
* **Authentication errors are never retried** (401/403), and a provider can opt out of retrying
  429 as well (the SEC: "do not hammer SEC after a 403/429").
* **Nothing but the status is recorded**: metrics carry the provider id and the status class, never
  a URL, a query string or a header, because a FRED request carries its key in the query.

The wrapper returns the final ``httpx.Response`` without raising, exactly as ``httpx.Client`` does;
the adapter keeps calling ``raise_for_status()`` so its own error handling is unchanged.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from trading_platform.data_sources.errors import SafeProviderError
from trading_platform.data_sources.health import ProviderHealth, check_health
from trading_platform.data_sources.metrics import (
    DEFAULT_METRICS,
    DataMetrics,
    error_type_for_status,
)
from trading_platform.data_sources.rate_limit import (
    DailyRequestBudget,
    QuotaExhausted,
    TokenBucketRateLimiter,
)
from trading_platform.data_sources.raw_model import ProviderSchemaDrift
from trading_platform.data_sources.retry import (
    AUTH_ERROR_STATUS_CODES,
    BACKOFF_SCHEDULE_SECONDS,
    RETRYABLE_STATUS_CODES,
    is_retryable_method,
    next_retry_delay,
    parse_retry_after,
)

#: A Retry-After longer than this is not waited out inside a request: the request fails instead and
#: the caller (a job with its own backoff) decides.
MAX_RETRY_AFTER_SECONDS = 30.0


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = len(BACKOFF_SCHEDULE_SECONDS)
    retry_statuses: frozenset[int] = RETRYABLE_STATUS_CODES
    retry_transport_errors: bool = True
    max_retry_after_seconds: float = MAX_RETRY_AFTER_SECONDS

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.retry_statuses & AUTH_ERROR_STATUS_CODES:
            raise ValueError("authentication errors are never retried (M0.39)")


#: One attempt, no retry: health probes and callers that want to see the first failure.
NO_RETRY = RetryPolicy(max_attempts=1)


def _transport_error_type(exc: httpx.TransportError) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.ConnectError):
        return "connect"
    return "network"


@dataclass
class ProviderHttp:
    """A provider-scoped synchronous HTTP client."""

    provider: str
    base_url: str = ""
    transport: httpx.BaseTransport | None = None
    headers: Mapping[str, str] = field(default_factory=dict)
    rate_limiter: TokenBucketRateLimiter | None = None
    budget: DailyRequestBudget | None = None
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    metrics: DataMetrics = field(default_factory=lambda: DEFAULT_METRICS)
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    timeout: float = 30.0
    jitter: Callable[[], float] | None = None

    def __post_init__(self) -> None:
        self._client = httpx.Client(
            base_url=self.base_url,
            transport=self.transport,
            headers=dict(self.headers),
            timeout=self.timeout,
        )
        self.last_success_at: datetime | None = None

    # -- the httpx.Client surface the adapters already use ---------------------------------------
    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> ProviderHttp:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        retry: RetryPolicy | None = None,
    ) -> httpx.Response:
        return self.request("GET", url, params=params, headers=headers, retry=retry)

    def post(
        self,
        url: str,
        *,
        json: Any = None,
        headers: Mapping[str, str] | None = None,
        safe_read: bool = False,
        retry: RetryPolicy | None = None,
    ) -> httpx.Response:
        """A POST is retried only when the adapter says it is a read (``safe_read=True``)."""

        return self.request(
            "POST", url, json=json, headers=headers, safe_read=safe_read, retry=retry
        )

    # -- the request loop ------------------------------------------------------------------------
    def _acquire(self) -> None:
        budget = self.budget
        if budget is not None and not budget.try_spend():
            self.metrics.error(self.provider, "rate_limited")
            raise QuotaExhausted(self.provider, budget.resets_at())
        limiter = self.rate_limiter
        if limiter is None:
            return
        if not limiter.try_acquire():
            self.sleep(limiter.seconds_until_available())
            limiter.try_acquire()

    def _record_remaining(self) -> None:
        limiter = self.rate_limiter
        if limiter is not None and hasattr(limiter, "available"):
            self.metrics.rate_limit_remaining(self.provider, limiter.available())

    def _delay(self, attempt: int, response: httpx.Response | None, policy: RetryPolicy) -> float:
        """Seconds to wait before attempt number ``attempt`` (1-based, so the first retry is 1)."""

        if response is not None:
            advised = parse_retry_after(response.headers)
            if advised is not None:
                return min(advised, policy.max_retry_after_seconds)
        return next_retry_delay(attempt, jitter=self.jitter)

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        headers: Mapping[str, str] | None = None,
        safe_read: bool = False,
        retry: RetryPolicy | None = None,
    ) -> httpx.Response:
        policy = retry if retry is not None else self.retry
        may_retry = is_retryable_method(method) or safe_read
        attempts = policy.max_attempts if may_retry else 1
        last_response: httpx.Response | None = None
        for attempt in range(attempts):
            if attempt:
                self.sleep(self._delay(attempt, last_response, policy))
            self._acquire()
            started = self.clock()
            try:
                response = self._client.request(
                    method, url, params=params, json=json, headers=headers
                )
            except httpx.TransportError as exc:
                latency_ms = (self.clock() - started) * 1000.0
                self.metrics.request(self.provider, "transport_error", latency_ms)
                self.metrics.error(self.provider, _transport_error_type(exc))
                self._record_remaining()
                last_response = None
                if policy.retry_transport_errors and attempt + 1 < attempts:
                    continue
                raise
            latency_ms = (self.clock() - started) * 1000.0
            self.metrics.request(self.provider, response.status_code, latency_ms)
            self._record_remaining()
            if response.status_code < 400:
                self.last_success_at = self.now()
                self.metrics.success(self.provider)
                return response
            self.metrics.error(self.provider, error_type_for_status(response.status_code))
            last_response = response
            if response.status_code in policy.retry_statuses and attempt + 1 < attempts:
                continue
            return response
        raise AssertionError("unreachable: the loop returns or raises")  # pragma: no cover

    # -- health (M0.37) --------------------------------------------------------------------------
    def health(self, ping: Callable[[], object]) -> ProviderHealth:
        """Run the adapter's cheapest call once (no retry) and report UP / DEGRADED / DOWN.

        A response that is an HTTP error counts as DOWN, because ``ping`` is expected to call
        ``raise_for_status()``. DEGRADED means the limiter is empty. The reported error is the
        status or the exception type only: an httpx error message carries the request URL, and a
        FRED URL carries the API key.
        """

        def sanitized() -> object:
            try:
                return ping()
            except httpx.HTTPStatusError as exc:
                raise RuntimeError(f"HTTP {exc.response.status_code}") from None
            except (SafeProviderError, ProviderSchemaDrift, QuotaExhausted):
                raise  # their messages hold no URL or key by construction
            except Exception as exc:
                raise RuntimeError(type(exc).__name__) from None

        remaining: int | None = None
        limiter = self.rate_limiter
        if limiter is not None and hasattr(limiter, "available"):
            remaining = int(limiter.available())
        return check_health(
            ping=sanitized,
            last_success_at=self.last_success_at,
            rate_limit_remaining=remaining,
            clock=self.clock,
            now=self.now,
        )

    def probe(
        self,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> ProviderHealth:
        """A health check that is one GET with no retry."""

        def ping() -> None:
            self.get(url, params=params, headers=headers, retry=NO_RETRY).raise_for_status()

        return self.health(ping)
