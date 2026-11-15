"""The provider HTTP layer (M0.37 health, M0.39 retry, M0.40 rate limit, M0.47 metrics)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest

from trading_platform.data_sources.http import (
    MAX_RETRY_AFTER_SECONDS,
    NO_RETRY,
    ProviderHttp,
    RetryPolicy,
)
from trading_platform.data_sources.metrics import DataMetrics
from trading_platform.data_sources.rate_limit import TokenBucketRateLimiter

NOW = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)


class Script:
    """A transport that plays a list of outcomes, one per request, and records the requests."""

    def __init__(self, *outcomes: httpx.Response | Exception) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make(
    script: Script,
    *,
    retry: RetryPolicy | None = None,
    limiter: TokenBucketRateLimiter | None = None,
    **extra: object,
) -> tuple[ProviderHttp, DataMetrics, list[float]]:
    metrics = DataMetrics(wall_clock=lambda: 5000.0)
    slept: list[float] = []
    kwargs: dict[str, object] = {
        "provider": "fred",
        "transport": httpx.MockTransport(script),
        "metrics": metrics,
        "sleep": slept.append,
        "jitter": lambda: 0.0,
        "now": lambda: NOW,
        **extra,
    }
    if retry is not None:
        kwargs["retry"] = retry
    if limiter is not None:
        kwargs["rate_limiter"] = limiter
    return ProviderHttp(**kwargs), metrics, slept  # type: ignore[arg-type]


def ok() -> httpx.Response:
    return httpx.Response(200, json={"ok": True})


def status(code: int, **headers: str) -> httpx.Response:
    return httpx.Response(code, headers=headers)


# ---- the happy path -----------------------------------------------------------------------------


def test_a_successful_get_is_one_request_and_is_recorded() -> None:
    script = Script(ok())
    http, metrics, slept = make(script)
    response = http.get("https://example.test/x")
    assert response.json() == {"ok": True} and len(script.requests) == 1 and slept == []
    assert metrics.get("data_provider_requests_total", provider="fred", status="200") == 1
    assert metrics.get("data_provider_last_success_timestamp", provider="fred") == 5000.0
    assert metrics.get("data_provider_latency_ms", provider="fred") is not None
    assert http.last_success_at == NOW


def test_base_url_default_headers_and_per_request_headers_are_sent() -> None:
    script = Script(ok())
    http, _, _ = make(script, base_url="https://example.test", headers={"User-Agent": "ua-1"})
    http.get("/path", params={"a": "1"}, headers={"X-Key": "k"})
    (request,) = script.requests
    assert str(request.url) == "https://example.test/path?a=1"
    assert request.headers["User-Agent"] == "ua-1" and request.headers["X-Key"] == "k"


# ---- retry (M0.39) ------------------------------------------------------------------------------


def test_a_transient_status_is_retried_on_the_m039_schedule() -> None:
    script = Script(status(503), status(502), status(500), status(504), ok())
    http, metrics, slept = make(script)
    assert http.get("https://example.test/x").status_code == 200
    assert len(script.requests) == 5
    assert slept == [1.0, 2.0, 4.0, 8.0]  # immediate, then +1, +2, +4, +8 (jitter pinned to 0)
    assert metrics.get("data_provider_requests_total", provider="fred", status="503") == 1
    assert metrics.get("data_provider_requests_total", provider="fred", status="200") == 1
    assert (
        metrics.get("data_provider_errors_total", provider="fred", error_type="server_error") == 4
    )


def test_after_five_attempts_the_last_response_is_returned_not_raised() -> None:
    script = Script(status(503))
    http, _, slept = make(script)
    response = http.get("https://example.test/x")
    assert response.status_code == 503 and len(script.requests) == 5
    assert slept == [1.0, 2.0, 4.0, 8.0]


def test_retry_after_seconds_is_honoured() -> None:
    script = Script(status(429, **{"Retry-After": "3"}), ok())
    http, _, slept = make(script)
    http.get("https://example.test/x")
    assert slept == [3.0]


def test_a_huge_retry_after_is_capped() -> None:
    script = Script(status(503, **{"Retry-After": "86400"}), ok())
    http, _, slept = make(script)
    http.get("https://example.test/x")
    assert slept == [MAX_RETRY_AFTER_SECONDS]


@pytest.mark.parametrize("code", [401, 403])
def test_authentication_errors_are_never_retried(code: int) -> None:
    script = Script(status(code), ok())
    http, metrics, slept = make(script)
    assert http.get("https://example.test/x").status_code == code
    assert len(script.requests) == 1 and slept == []
    assert metrics.get("data_provider_errors_total", provider="fred", error_type="auth") == 1


def test_a_400_is_an_error_not_a_success() -> None:
    script = Script(status(400))
    http, metrics, _ = make(script)
    assert http.get("https://example.test/x").status_code == 400
    assert http.last_success_at is None
    assert metrics.get("data_provider_last_success_timestamp", provider="fred") is None
    assert (
        metrics.get("data_provider_errors_total", provider="fred", error_type="client_error") == 1
    )


def test_a_399_is_still_a_success() -> None:
    script = Script(status(399))
    http, metrics, _ = make(script)
    http.get("https://example.test/x")
    assert http.last_success_at is not None
    assert metrics.get("data_provider_last_success_timestamp", provider="fred") == 5000.0


def test_a_client_error_is_not_retried() -> None:
    script = Script(status(404), ok())
    http, metrics, _ = make(script)
    assert http.get("https://example.test/x").status_code == 404
    assert len(script.requests) == 1
    assert (
        metrics.get("data_provider_errors_total", provider="fred", error_type="client_error") == 1
    )


def test_a_provider_can_decline_to_retry_a_429() -> None:
    sec = RetryPolicy(retry_statuses=frozenset({500, 502, 503, 504}))
    script = Script(status(429), ok())
    http, _, slept = make(script, retry=sec)
    assert http.get("https://example.test/x").status_code == 429
    assert len(script.requests) == 1 and slept == []


def test_a_policy_cannot_retry_authentication_errors() -> None:
    with pytest.raises(ValueError, match="never retried"):
        RetryPolicy(retry_statuses=frozenset({401, 503}))
    with pytest.raises(ValueError, match="max_attempts"):
        RetryPolicy(max_attempts=0)


def test_a_post_is_not_retried_unless_the_adapter_says_it_reads() -> None:
    script = Script(status(503), ok())
    http, _, slept = make(script)
    assert http.post("https://example.test/x", json={"a": 1}).status_code == 503
    assert len(script.requests) == 1 and slept == []

    script = Script(status(503), ok())
    http, _, slept = make(script)
    assert http.post("https://example.test/x", json={"a": 1}, safe_read=True).status_code == 200
    assert len(script.requests) == 2 and slept == [1.0]


def test_a_per_call_policy_overrides_the_client_default() -> None:
    script = Script(status(503), ok())
    http, _, _ = make(script)
    assert http.get("https://example.test/x", retry=NO_RETRY).status_code == 503
    assert len(script.requests) == 1


# ---- transport errors ---------------------------------------------------------------------------


def test_a_dropped_connection_is_retried_and_recorded() -> None:
    script = Script(httpx.ConnectError("refused"), ok())
    http, metrics, slept = make(script)
    assert http.get("https://example.test/x").status_code == 200
    assert slept == [1.0]
    assert (
        metrics.get("data_provider_requests_total", provider="fred", status="transport_error") == 1
    )
    assert metrics.get("data_provider_errors_total", provider="fred", error_type="connect") == 1


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (httpx.ReadTimeout("slow"), "timeout"),
        (httpx.ConnectTimeout("slow"), "timeout"),
        (httpx.ConnectError("refused"), "connect"),
        (httpx.ReadError("reset"), "network"),
    ],
)
def test_transport_errors_are_filed_by_kind_and_raised_when_attempts_run_out(
    exc: Exception, kind: str
) -> None:
    script = Script(exc)
    http, metrics, slept = make(script)
    with pytest.raises(type(exc)):
        http.get("https://example.test/x")
    assert len(script.requests) == 5 and len(slept) == 4
    assert metrics.get("data_provider_errors_total", provider="fred", error_type=kind) == 5


def test_a_transport_error_can_be_left_unretried_by_policy() -> None:
    script = Script(httpx.ConnectError("refused"), ok())
    http, _, _ = make(script, retry=RetryPolicy(retry_transport_errors=False))
    with pytest.raises(httpx.ConnectError):
        http.get("https://example.test/x")
    assert len(script.requests) == 1


# ---- the rate limiter (M0.40) -------------------------------------------------------------------


class CountingLimiter(TokenBucketRateLimiter):
    def __init__(self, tokens: list[bool]) -> None:
        super().__init__(60)
        self.answers = tokens
        self.calls = 0

    def try_acquire(self, cost: float = 1.0) -> bool:
        self.calls += 1
        return self.answers.pop(0) if self.answers else True

    def seconds_until_available(self, cost: float = 1.0) -> float:
        return 2.5


def test_every_attempt_including_a_retry_passes_the_limiter() -> None:
    limiter = CountingLimiter([])
    script = Script(status(503), ok())
    http, _, _ = make(script, limiter=limiter)
    http.get("https://example.test/x")
    assert limiter.calls == 2


def test_an_empty_limiter_makes_the_request_wait_for_a_token() -> None:
    limiter = CountingLimiter([False, True])
    script = Script(ok())
    http, _, slept = make(script, limiter=limiter)
    http.get("https://example.test/x")
    assert slept == [2.5] and limiter.calls == 2 and len(script.requests) == 1


def test_the_remaining_tokens_are_reported_as_a_metric() -> None:
    now = [0.0]
    limiter = TokenBucketRateLimiter(60, capacity=10, clock=lambda: now[0])
    script = Script(ok())
    http, metrics, _ = make(script, limiter=limiter)
    http.get("https://example.test/x")
    assert metrics.get("data_provider_rate_limit_remaining", provider="fred") == 9


# ---- nothing secret reaches the metrics ---------------------------------------------------------


def test_no_url_query_or_header_value_appears_in_the_metrics() -> None:
    script = Script(status(503), ok())
    http, metrics, _ = make(script, headers={"User-Agent": "contact-owner@example.test"})
    http.get("https://example.test/secret-path", params={"api_key": "SECRET-KEY-VALUE"})
    text = metrics.render_prometheus() + repr(metrics.snapshot())
    for needle in ("SECRET-KEY-VALUE", "secret-path", "example.test", "contact-owner"):
        assert needle not in text


# ---- health (M0.37) -----------------------------------------------------------------------------


def test_health_is_up_when_the_ping_works_and_reports_latency() -> None:
    http, _, _ = make(Script(ok()))
    result = http.health(
        lambda: http.get("https://example.test/x", retry=NO_RETRY).raise_for_status()
    )
    assert result.status == "UP" and result.latency_ms is not None and result.error is None
    assert result.last_success_at is not None


def test_health_is_down_when_the_ping_fails_and_does_not_retry() -> None:
    script = Script(status(503))
    http, _, slept = make(script)
    result = http.health(
        lambda: http.get("https://example.test/x", retry=NO_RETRY).raise_for_status()
    )
    assert result.status == "DOWN" and "503" in (result.error or "")
    assert len(script.requests) == 1 and slept == []


def test_health_is_degraded_when_the_limiter_is_empty() -> None:
    limiter = TokenBucketRateLimiter(60, capacity=1, clock=lambda: 0.0)
    limiter.try_acquire()
    http, _, _ = make(Script(ok()), limiter=limiter)
    assert http.health(lambda: None).status == "DEGRADED"


def test_health_reports_the_remaining_budget() -> None:
    limiter = TokenBucketRateLimiter(60, capacity=5, clock=lambda: 0.0)
    http, _, _ = make(Script(ok()), limiter=limiter)
    assert http.health(lambda: None).rate_limit_remaining == 5


def test_the_client_is_a_context_manager_and_closes() -> None:
    script = Script(ok())
    http, _, _ = make(script)
    with http as inner:
        assert inner.get("https://example.test/x").status_code == 200
    with pytest.raises(RuntimeError):
        http.get("https://example.test/x")


def test_jitter_is_added_to_the_scheduled_delay() -> None:
    script = Script(status(503), ok())
    call: Callable[[], float] = lambda: 0.25  # noqa: E731
    http, _, slept = make(script, jitter=call)
    http.get("https://example.test/x")
    assert slept == [1.25]
