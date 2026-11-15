"""M1.45 Performance sanity gates - "M1 is not a performance-optimization
milestone, but obvious pathological behavior should be caught."

``GET /health/live`` p95 < 50ms is checked here (no infrastructure needed).
The database-backed targets - ``GET /auth/me`` p95 < 100ms with a warm DB,
self-test job enqueue p95 < 150ms, worker pickup delay bounded by the
polling interval, and "do not weaken password hashing" - live in
tests/integration/test_performance_postgres.py (they need a real
PostgreSQL and skip without one).

TestClient uses an in-process ASGI transport, not a real socket, so this
measures the handler's own overhead, not network latency. That is still a
meaningful regression guard against something pathological (an accidental
blocking call, a new dependency doing real work) on the hot path.
"""

import time

from fastapi.testclient import TestClient

from trading_platform.main import create_app

_HEALTH_LIVE_P95_TARGET_SECONDS = 0.050
_SAMPLE_COUNT = 30


def _p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    index = min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))
    return ordered[index]


def test_health_live_p95_is_under_50ms_locally(settings_factory) -> None:
    app = create_app(settings_factory(app_env="test"))
    with TestClient(app) as client:
        client.get("/health/live")  # warm up: import/JIT/first-call overhead isn't the target

        durations = []
        for _ in range(_SAMPLE_COUNT):
            start = time.perf_counter()
            response = client.get("/health/live")
            durations.append(time.perf_counter() - start)
            assert response.status_code == 200

    p95 = _p95(durations)
    assert p95 < _HEALTH_LIVE_P95_TARGET_SECONDS, (
        f"GET /health/live p95 was {p95 * 1000:.1f}ms, "
        f"over M1.45's {_HEALTH_LIVE_P95_TARGET_SECONDS * 1000:.0f}ms local diagnostic target"
    )
