"""M1.45 database-backed performance sanity gates, against a real PostgreSQL
(throwaway schema; skipped when no database is reachable).

Diagnostic targets, not SLAs: ``GET /auth/me`` p95 < 100 ms with a warm DB,
self-test job enqueue p95 < 150 ms, worker pickup delay < polling interval +
ordinary DB latency. Login has *no* low-latency target: Argon2 must keep
costing CPU/memory ("Do not weaken password hashing to satisfy login latency
cosmetics").
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest
from argon2 import PasswordHasher

from tests.integration.conftest import Factory
from trading_platform.api.dependencies import get_db
from trading_platform.core.clock import SystemClock
from trading_platform.core.security import hash_password
from trading_platform.db.models.user import User
from trading_platform.jobs.worker import Worker, WorkerConfig
from trading_platform.main import create_app

_SAMPLES = 30
COOKIE = "trading_session_dev"


def _p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    return ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]


@pytest.fixture
async def client(factory: Factory, settings_factory) -> AsyncIterator[httpx.AsyncClient]:
    """The real app (real auth service, real queue, real SQL) over an ASGI
    transport, with `get_db` pointed at the throwaway schema."""

    async with factory() as session:
        session.add(
            User(
                id=uuid.uuid4(),
                email="owner@example.com",
                password_hash=hash_password("perf-test-password"),
                is_active=True,
                is_owner=True,
                updated_at=datetime.now(UTC),
            )
        )
        await session.commit()

    settings = settings_factory(session_cookie_name=COOKIE, session_cookie_secure=False)
    app = create_app(settings)

    async def _db() -> AsyncIterator[object]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        yield http


async def _login(client: httpx.AsyncClient) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login", json={"email": "owner@example.com", "password": "perf-test-password"}
    )
    assert response.status_code == 200
    return {"X-CSRF-Token": client.cookies["trading_csrf"]}


async def test_auth_me_p95_is_under_100ms_with_a_warm_db(client: httpx.AsyncClient) -> None:
    await _login(client)
    await client.get("/api/v1/auth/me")  # warm-up

    durations = []
    for _ in range(_SAMPLES):
        start = time.perf_counter()
        response = await client.get("/api/v1/auth/me")
        durations.append(time.perf_counter() - start)
        assert response.status_code == 200

    assert _p95(durations) < 0.100, f"GET /auth/me p95 {_p95(durations) * 1000:.1f}ms > 100ms"


async def test_self_test_enqueue_p95_is_under_150ms(client: httpx.AsyncClient) -> None:
    headers = await _login(client)
    await client.post("/api/v1/jobs/self-test", json={}, headers=headers)  # warm-up

    durations = []
    for _ in range(_SAMPLES):
        start = time.perf_counter()
        response = await client.post("/api/v1/jobs/self-test", json={}, headers=headers)
        durations.append(time.perf_counter() - start)
        assert response.status_code == 202

    assert _p95(durations) < 0.150, f"enqueue p95 {_p95(durations) * 1000:.1f}ms > 150ms"


async def test_worker_pickup_delay_is_bounded_by_the_polling_interval(
    client: httpx.AsyncClient, factory: Factory
) -> None:
    headers = await _login(client)
    poll_interval = 0.2
    worker = Worker(
        session_factory=factory,
        clock=SystemClock(),
        config=WorkerConfig(poll_interval_seconds=poll_interval),
        worker_id="perf-worker",
    )
    stop = asyncio.Event()
    loop_task = asyncio.create_task(worker.run(stop))
    await asyncio.sleep(0.1)  # worker is idle-polling

    delays = []
    try:
        for _ in range(5):
            start = time.perf_counter()
            created = (await client.post("/api/v1/jobs/self-test", json={}, headers=headers)).json()
            while True:
                job = (await client.get(f"/api/v1/jobs/{created['id']}")).json()
                if job["status"] == "succeeded":
                    break
                assert time.perf_counter() - start < 5, "job never finished"
                await asyncio.sleep(0.02)
            delays.append(time.perf_counter() - start)
    finally:
        stop.set()
        await asyncio.wait_for(loop_task, timeout=5)

    # polling interval + ordinary DB latency (generous slack for CI noise)
    assert max(delays) < poll_interval + 1.0, f"pickup delays {[round(d, 3) for d in delays]}"


def test_password_hashing_has_not_been_weakened_for_latency() -> None:
    """Login has no cosmetic low-latency target: the hasher must stay at (at
    least) the argon2-cffi RFC 9106 low-memory profile, i.e. Argon2id with
    the library's own default cost."""

    default = PasswordHasher()
    hashed = hash_password("x")
    assert hashed.startswith("$argon2id$")
    assert f"m={default.memory_cost}" in hashed
    assert f"t={default.time_cost}" in hashed
    assert f"p={default.parallelism}" in hashed
    assert default.memory_cost >= 19 * 1024  # OWASP's minimum Argon2id memory (19 MiB)
