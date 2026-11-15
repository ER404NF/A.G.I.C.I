"""M1.5.4/M1.15.4: ``/api/v1/jobs`` routes through the real app, auth,
CSRF and dependencies — with the queue replaced by an in-memory fake
(the real SQL is exercised in test_jobs_postgres.py)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.db.models.job import Job
from trading_platform.jobs.router import get_job_queue

COOKIE = "trading_session_dev"


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: dict[uuid.UUID, Job] = {}

    async def enqueue(self, job_type, payload, *, idempotency_key=None, **_):
        if idempotency_key is not None:
            for job in self.jobs.values():
                if (job.job_type, job.idempotency_key) == (job_type, idempotency_key):
                    return job, False
        job = Job(
            id=uuid.uuid4(),
            job_type=job_type,
            status="queued",
            priority=100,
            payload=payload,
            result=None,
            error_code=None,
            error_message=None,
            attempt_count=0,
            max_attempts=3,
            available_at=datetime.now(UTC),
            created_at=datetime.now(UTC),
            started_at=None,
            finished_at=None,
            idempotency_key=idempotency_key,
        )
        self.jobs[job.id] = job
        return job, True

    async def get(self, job_id):
        return self.jobs.get(job_id)

    async def cancel(self, job_id):  # pragma: no cover - not routed in M1
        return False


@pytest.fixture
def env(settings_factory):
    app, repo, _, _ = build_auth_app(
        settings_factory, session_cookie_name=COOKIE, session_cookie_secure=False
    )
    queue = FakeQueue()
    app.dependency_overrides[get_job_queue] = lambda: queue
    with TestClient(app) as client:
        yield client, queue, app.state.fake_session, repo


def _sign_in(client: TestClient) -> dict[str, str]:
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    return {"X-CSRF-Token": client.cookies["trading_csrf"]}


def _job_audit_events(session) -> list:
    return [e for e in session.added if getattr(e, "category", None) == "job"]


def test_enqueue_requires_authentication_then_csrf(env) -> None:
    client, queue, _, _ = env
    assert client.post("/api/v1/jobs/self-test", json={}).status_code == 401
    _sign_in(client)
    forged = client.post("/api/v1/jobs/self-test", json={}, headers={"X-CSRF-Token": "forged"})
    assert forged.status_code == 403
    assert not queue.jobs


def test_enqueue_creates_a_job_and_audits_it_in_the_same_transaction(env) -> None:
    client, queue, session, _ = env
    headers = _sign_in(client)
    commits_before = session.commits

    response = client.post("/api/v1/jobs/self-test", json={"message": "hi"}, headers=headers)

    assert response.status_code == 202
    body = response.json()
    assert body["job_type"] == "system.self_test"
    assert body["status"] == "queued"
    assert "payload" not in body
    (job,) = queue.jobs.values()
    assert job.payload == {"message": "hi"}
    assert str(job.id) == body["id"]
    (event,) = _job_audit_events(session)
    assert (event.operation, event.resource_id) == ("created", str(job.id))
    assert event.metadata_ == {"job_type": "system.self_test"}
    assert session.commits == commits_before + 1


def test_default_message_and_validation(env) -> None:
    client, queue, _, _ = env
    headers = _sign_in(client)
    assert client.post("/api/v1/jobs/self-test", json={}, headers=headers).status_code == 202
    assert next(iter(queue.jobs.values())).payload == {"message": "hello-worker"}
    empty = client.post("/api/v1/jobs/self-test", json={"message": ""}, headers=headers)
    assert empty.status_code == 422
    extra = client.post("/api/v1/jobs/self-test", json={"extra": 1}, headers=headers)
    assert extra.status_code == 422


def test_idempotency_key_returns_the_same_logical_job_without_a_second_audit(env) -> None:
    client, queue, session, _ = env
    headers = {**_sign_in(client), "Idempotency-Key": "abc-123"}

    first = client.post("/api/v1/jobs/self-test", json={}, headers=headers)
    again = client.post("/api/v1/jobs/self-test", json={}, headers=headers)

    assert (first.status_code, again.status_code) == (202, 200)
    assert first.json()["id"] == again.json()["id"]
    assert len(queue.jobs) == 1
    assert len(_job_audit_events(session)) == 1


def test_overlong_idempotency_key_is_a_validation_error(env) -> None:
    client, _, _, _ = env
    headers = {**_sign_in(client), "Idempotency-Key": "k" * 201}
    response = client.post("/api/v1/jobs/self-test", json={}, headers=headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_get_job_requires_auth_and_reports_not_found(env) -> None:
    client, queue, _, _ = env
    assert client.get(f"/api/v1/jobs/{uuid.uuid4()}").status_code == 401
    headers = _sign_in(client)

    missing = client.get(f"/api/v1/jobs/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "JOB_NOT_FOUND"
    assert client.get("/api/v1/jobs/not-a-uuid").status_code == 422

    created = client.post("/api/v1/jobs/self-test", json={}, headers=headers).json()
    fetched = client.get(f"/api/v1/jobs/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == created
    assert len(queue.jobs) == 1


def test_a_non_owner_cannot_use_the_job_routes(env) -> None:
    client, _, _, repo = env
    headers = _sign_in(client)
    next(iter(repo.users.values())).is_owner = False
    assert client.post("/api/v1/jobs/self-test", json={}, headers=headers).status_code == 403
    assert client.get(f"/api/v1/jobs/{uuid.uuid4()}").status_code == 403
