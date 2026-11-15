"""``/api/v1/market-data/backfills`` through the real app, auth and CSRF (planner and queue
replaced by fakes; the planner and the executor are tested against PostgreSQL elsewhere)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from tests.integration.test_jobs_routes import FakeQueue
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from tests.unit.marketdata.test_canonical_models import INSTRUMENT, MIN, T0
from trading_platform.api.routes.market_data import get_market_data_service
from trading_platform.api.routes.market_data_backfill import _queue
from trading_platform.marketdata.backfill import BACKFILL_JOB_TYPE, BackfillRequest
from trading_platform.marketdata.enums import MarketDataQuality
from trading_platform.marketdata.providers import registry
from trading_platform.marketdata.query_service import (
    BackfillPlan,
    InstrumentNotFoundError,
    SourceInfo,
)

SOURCE = SourceInfo("alpaca", "iex", MarketDataQuality.FREE_EXCHANGE_LIMITED)
BODY = {
    "instrument_id": str(INSTRUMENT),
    "timeframe_seconds": 60,
    "start": "2023-11-14T22:14:00Z",
    "end": "2023-11-14T23:14:00Z",
}


class RecordingQueue(FakeQueue):
    def __init__(self) -> None:
        super().__init__()
        self.priorities: list[int] = []

    async def enqueue(self, job_type, payload, *, priority=100, **kwargs):  # type: ignore[no-untyped-def]
        self.priorities.append(priority)
        return await super().enqueue(job_type, payload, **kwargs)


class StubPlanner:
    def __init__(self) -> None:
        self.plan = BackfillPlan(
            request=BackfillRequest(INSTRUMENT, "alpaca", "iex", 60, T0, T0 + 60 * MIN),
            source=SOURCE,
            missing=[(T0, T0 + 60 * MIN)],
        )
        self.calls: list[dict] = []  # type: ignore[type-arg]
        self.unknown = False

    async def plan_backfill(self, instrument_id, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append({"instrument_id": instrument_id, **kwargs})
        if self.unknown:
            raise InstrumentNotFoundError(str(instrument_id))
        return self.plan


@pytest.fixture
def env(settings_factory, monkeypatch):  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )
    planner, queue = StubPlanner(), RecordingQueue()
    app.dependency_overrides[get_market_data_service] = lambda: planner
    app.dependency_overrides[_queue] = lambda: queue
    monkeypatch.setitem(registry.ADAPTER_FACTORIES, "alpaca", lambda: None)  # an adapter exists
    with TestClient(app) as client:
        yield client, planner, queue, app.state.fake_session


def _sign_in(client: TestClient) -> dict[str, str]:
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    return {"X-CSRF-Token": client.cookies["trading_csrf"]}


def test_every_backfill_route_needs_auth_and_csrf(env) -> None:  # type: ignore[no-untyped-def]
    client, _, _, _ = env
    assert client.post("/api/v1/market-data/backfills", json=BODY).status_code == 401
    assert client.get(f"/api/v1/market-data/backfills/{uuid.uuid4()}").status_code == 401
    _sign_in(client)
    forged = client.post(
        "/api/v1/market-data/backfills", json=BODY, headers={"X-CSRF-Token": "forged"}
    )
    assert forged.status_code == 403


def test_a_missing_range_enqueues_one_idempotent_job_and_audits_it(env) -> None:  # type: ignore[no-untyped-def]
    client, planner, queue, session = env
    headers = _sign_in(client)
    first = client.post("/api/v1/market-data/backfills", json=BODY, headers=headers)
    assert first.status_code == 202
    body = first.json()
    assert body["status"] == "QUEUED" and body["job_id"]
    assert body["source"] == {
        "provider_id": "alpaca",
        "feed_id": "iex",
        "quality": "FREE_EXCHANGE_LIMITED",
    }
    assert body["missing"] == [{"start_ns": str(T0), "end_ns": str(T0 + 60 * MIN)}]  # strings
    (job,) = queue.jobs.values()
    assert job.job_type == BACKFILL_JOB_TYPE and queue.priorities == [50]  # ahead of the default
    assert job.payload["provider_id"] == "alpaca" and job.payload["start_ns"] == T0
    assert [e for e in session.added if getattr(e, "category", None) == "job"]

    again = client.post("/api/v1/market-data/backfills", json=BODY, headers=headers)
    assert again.status_code == 200 and again.json()["status"] == "EXISTING"
    assert again.json()["job_id"] == body["job_id"] and len(queue.jobs) == 1  # no duplicate
    assert planner.calls[0]["timeframe_seconds"] == 60


def test_the_range_is_planned_by_the_server_never_by_a_browser_named_provider(env) -> None:  # type: ignore[no-untyped-def]
    client, planner, _, _ = env
    headers = _sign_in(client)
    forged = client.post(
        "/api/v1/market-data/backfills",
        json={**BODY, "provider_url": "https://evil.example"},
        headers=headers,
    )
    assert forged.status_code == 422  # unknown fields are refused outright
    assert planner.calls == []


def test_covered_withheld_and_unavailable_ranges_enqueue_nothing(env) -> None:  # type: ignore[no-untyped-def]
    client, planner, queue, _ = env
    headers = _sign_in(client)

    planner.plan.missing = []
    covered = client.post("/api/v1/market-data/backfills", json=BODY, headers=headers)
    assert covered.status_code == 200 and covered.json()["status"] == "ALREADY_COVERED"

    planner.plan.notes = ["newest window withheld by the provider: it waits, it is not fetched"]
    withheld = client.post("/api/v1/market-data/backfills", json=BODY, headers=headers)
    assert withheld.json()["status"] == "NOTHING_FETCHABLE" and withheld.json()["notes"]

    planner.plan = BackfillPlan(unavailable_reason="Alpaca is not configured")
    none = client.post("/api/v1/market-data/backfills", json=BODY, headers=headers)
    assert none.json()["status"] == "UNAVAILABLE"
    assert none.json()["reason"] == "Alpaca is not configured" and none.json()["job_id"] is None
    assert queue.jobs == {}


def test_alpaca_without_keys_is_unavailable_and_names_what_is_missing(
    env, monkeypatch, no_alpaca_keys
) -> None:  # type: ignore[no-untyped-def]
    client, _, queue, _ = env
    monkeypatch.delitem(registry.ADAPTER_FACTORIES, "alpaca")  # the built-in adapter, not a fake
    headers = _sign_in(client)
    response = client.post("/api/v1/market-data/backfills", json=BODY, headers=headers)
    body = response.json()
    assert response.status_code == 200 and body["status"] == "UNAVAILABLE"
    assert "Alpaca keys are not configured" in body["reason"]
    assert "ALPACA_API_KEY_ID" in body["reason"] and "ALPACA_API_SECRET_KEY" in body["reason"]
    assert body["job_id"] is None and queue.jobs == {}


def test_alpaca_with_keys_enqueues_the_job_without_a_fake(env, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, _, queue, _ = env
    monkeypatch.delitem(registry.ADAPTER_FACTORIES, "alpaca")
    monkeypatch.setenv("ALPACA_API_KEY_ID", "test-key-id")  # made-up values: nothing is contacted
    monkeypatch.setenv("ALPACA_API_SECRET_KEY", "test-secret")
    headers = _sign_in(client)
    response = client.post("/api/v1/market-data/backfills", json=BODY, headers=headers)
    assert response.status_code == 202 and response.json()["status"] == "QUEUED"
    assert len(queue.jobs) == 1
    assert "test-secret" not in response.text and "test-key-id" not in response.text


def test_a_provider_with_no_adapter_at_all_is_unavailable_not_a_doomed_job(
    env, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    client, planner, queue, _ = env
    planner.plan = BackfillPlan(
        request=BackfillRequest(INSTRUMENT, "yfinance", "public", 60, T0, T0 + 60 * MIN),
        source=SourceInfo("yfinance", "public", MarketDataQuality.UNOFFICIAL_PERSONAL),
        missing=[(T0, T0 + 60 * MIN)],
    )
    headers = _sign_in(client)
    response = client.post("/api/v1/market-data/backfills", json=BODY, headers=headers)
    assert response.json()["status"] == "UNAVAILABLE"
    assert response.json()["reason"] == "no adapter for yfinance exists in this build"
    assert queue.jobs == {}


def test_a_failed_job_does_not_block_a_deliberate_retry(env) -> None:  # type: ignore[no-untyped-def]
    client, _, queue, _ = env
    headers = _sign_in(client)
    first = client.post("/api/v1/market-data/backfills", json=BODY, headers=headers).json()
    (job,) = queue.jobs.values()
    job.status, job.finished_at = "failed", datetime.now(UTC)
    retry = client.post("/api/v1/market-data/backfills", json=BODY, headers=headers)
    assert retry.status_code == 202 and retry.json()["job_id"] != first["job_id"]
    assert len(queue.jobs) == 2


@pytest.mark.parametrize(
    "change",
    [
        {"end": "2023-11-14T22:14:00Z"},  # empty range
        {"timeframe_seconds": 0},
        {"start": "2001-01-01T00:00:00Z", "end": "2030-01-01T00:00:00Z"},  # absurdly large
    ],
)
def test_bad_ranges_are_validation_errors(env, change) -> None:  # type: ignore[no-untyped-def]
    client, _, queue, _ = env
    headers = _sign_in(client)
    response = client.post(
        "/api/v1/market-data/backfills", json={**BODY, **change}, headers=headers
    )
    assert response.status_code == 422 and queue.jobs == {}


def test_an_unknown_instrument_is_404(env) -> None:  # type: ignore[no-untyped-def]
    client, planner, _, _ = env
    planner.unknown = True
    headers = _sign_in(client)
    response = client.post("/api/v1/market-data/backfills", json=BODY, headers=headers)
    assert response.status_code == 404


def test_the_job_endpoint_only_shows_backfill_jobs(env) -> None:  # type: ignore[no-untyped-def]
    client, _, queue, _ = env
    headers = _sign_in(client)
    created = client.post("/api/v1/market-data/backfills", json=BODY, headers=headers).json()
    found = client.get(f"/api/v1/market-data/backfills/{created['job_id']}")
    assert found.status_code == 200 and found.json()["job_type"] == BACKFILL_JOB_TYPE
    assert "payload" not in found.json()
    other, _ = queue.jobs and (next(iter(queue.jobs.values())), None)
    other_id = uuid.uuid4()
    queue.jobs[other_id] = type(other)(
        id=other_id,
        job_type="system.self_test",
        status="queued",
        priority=100,
        payload={},
        result=None,
        error_code=None,
        error_message=None,
        attempt_count=0,
        max_attempts=3,
        available_at=datetime.now(UTC),
        created_at=datetime.now(UTC),
        started_at=None,
        finished_at=None,
        idempotency_key=None,
    )
    assert client.get(f"/api/v1/market-data/backfills/{other_id}").status_code == 404
    assert client.get(f"/api/v1/market-data/backfills/{uuid.uuid4()}").status_code == 404
