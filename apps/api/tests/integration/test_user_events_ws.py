"""M7.87: per-user events reach the system socket of that user only."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.user_events import MAX_QUEUED_EVENTS, UserEventHub
from trading_platform.api.ws_envelope import build_drawing_changed_envelope

COOKIE = "trading_session_dev"
URL = "/api/v1/ws/system"
NOW = datetime(2026, 3, 1, tzinfo=UTC)


def changed(version: int = 2, operation: str = "UPDATE"):  # type: ignore[no-untyped-def]
    return build_drawing_changed_envelope(
        drawing_id="d1",
        instrument_id="i1",
        version=version,
        operation=operation,
        occurred_at=NOW,
    )


@pytest.fixture
def env(settings_factory):  # type: ignore[no-untyped-def]
    app, repo, _, _ = build_auth_app(
        settings_factory,
        session_cookie_name=COOKIE,
        session_cookie_secure=False,
        app_frontend_origin="http://localhost:5173",
        ws_heartbeat_interval_seconds=30,
    )
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD}
            ).status_code
            == 200
        )
        owner = next(iter(repo.users.values()))
        yield client, app, owner


def test_the_envelope_carries_ids_and_a_version_but_no_drawing_content() -> None:
    envelope = changed(version=8, operation="CREATE")
    assert envelope.type == "drawing.changed"
    assert envelope.payload == {
        "drawing_id": "d1",
        "instrument_id": "i1",
        "version": 8,
        "operation": "CREATE",
    }


def test_publish_addresses_one_user_only() -> None:
    hub = UserEventHub()
    alice, bob = uuid.uuid4(), uuid.uuid4()
    a1, a2, b1 = hub.subscribe(alice), hub.subscribe(alice), hub.subscribe(bob)
    assert hub.publish(alice, changed()) == 2
    assert (a1._queue, a2._queue) != ([], [])  # noqa: SLF001
    assert len(b1._queue) == 0  # noqa: SLF001
    assert hub.publish(uuid.uuid4(), changed()) == 0
    a1.close()
    assert hub.subscriber_count(alice) == 1
    a2.close()
    assert hub.subscriber_count(alice) == 0


async def test_a_slow_subscriber_is_told_to_resync_instead_of_buffering_forever() -> None:
    hub = UserEventHub()
    user = uuid.uuid4()
    subscription = hub.subscribe(user)
    for version in range(MAX_QUEUED_EVENTS + 1):
        hub.publish(user, changed(version))
    assert await subscription.next() is None  # "you missed some, refetch"
    hub.publish(user, changed(999))
    fresh = await subscription.next()
    assert fresh is not None and fresh.payload["version"] == 999


def test_the_socket_delivers_events_for_its_own_user(env) -> None:  # type: ignore[no-untyped-def]
    client, app, owner = env
    with client.websocket_connect(URL) as ws:
        assert ws.receive_json()["type"] == "system.hello"
        assert app.state.user_event_hub.subscriber_count(owner.id) == 1
        app.state.user_event_hub.publish(uuid.uuid4(), changed(50))  # someone else's
        app.state.user_event_hub.publish(owner.id, changed(7, "DELETE"))
        message = ws.receive_json()
    assert message["type"] == "drawing.changed"
    assert message["payload"]["version"] == 7 and message["payload"]["operation"] == "DELETE"
    assert app.state.user_event_hub.subscriber_count(owner.id) == 0  # released on disconnect


def test_a_lagging_socket_receives_a_resync_message(env) -> None:  # type: ignore[no-untyped-def]
    client, app, owner = env
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        hub = app.state.user_event_hub
        (subscription,) = hub._subscriptions[owner.id]  # noqa: SLF001

        def flood() -> None:
            for version in range(MAX_QUEUED_EVENTS + 5):
                subscription.offer(changed(version))

        # on the server's own loop and without an await, so the handler cannot drain the queue
        # while it fills (offering from this thread raced with the handler under load)
        ws.portal.call(flood)
        seen = [ws.receive_json()["type"] for _ in range(1)]
    assert seen == ["system.resync"]
