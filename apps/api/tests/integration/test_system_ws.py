"""M1.14: ``WS /api/v1/ws/system`` — authenticated, versioned hello,
heartbeat/ping, clean disconnect, session lifecycle honoured."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tests.unit.auth.fakes import PASSWORD, build_auth_app

COOKIE = "trading_session_dev"
URL = "/api/v1/ws/system"


@pytest.fixture
def env(settings_factory):
    app, repo, clock, settings = build_auth_app(
        settings_factory,
        session_cookie_name=COOKIE,
        session_cookie_secure=False,
        app_frontend_origin="http://localhost:5173",
        ws_heartbeat_interval_seconds=1,
    )
    with TestClient(app) as client:
        yield client, repo, clock, settings


def _sign_in(client: TestClient) -> None:
    response = client.post(
        "/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD}
    )
    assert response.status_code == 200


def _assert_refused(client: TestClient, **kwargs) -> None:
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect(URL, **kwargs):
            pass
    assert excinfo.value.code == 1008


def test_anonymous_connection_is_refused(env) -> None:
    client, _, _, _ = env
    _assert_refused(client)


def test_garbage_cookie_is_refused(env) -> None:
    client, _, _, _ = env
    client.cookies.set(COOKIE, "garbage")
    _assert_refused(client)


def test_authenticated_client_gets_a_versioned_hello_first(env) -> None:
    client, _, _, _ = env
    _sign_in(client)
    with client.websocket_connect(URL) as ws:
        hello = ws.receive_json()
    assert hello["version"] == 1
    assert hello["type"] == "system.hello"
    assert set(hello) == {"version", "type", "event_id", "occurred_at", "payload"}
    assert set(hello["payload"]) == {"connection_id"}


def test_ping_is_answered_with_a_pong_for_the_same_connection(env) -> None:
    client, _, _, _ = env
    _sign_in(client)
    with client.websocket_connect(URL) as ws:
        connection_id = ws.receive_json()["payload"]["connection_id"]
        ws.send_json({"type": "ping"})
        pong = ws.receive_json()
        ws.send_text("ping")
        pong_text = ws.receive_json()
    assert pong["type"] == pong_text["type"] == "system.pong"
    assert pong["payload"]["connection_id"] == connection_id
    assert pong["event_id"] != pong_text["event_id"]


def test_unrelated_client_messages_are_ignored_not_fatal(env) -> None:
    client, _, _, _ = env
    _sign_in(client)
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_text("not json at all")
        ws.send_json({"type": "something-else"})
        ws.send_json(["ping"])
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "system.pong"


def test_server_sends_a_heartbeat_every_interval(env) -> None:
    client, _, _, _ = env
    _sign_in(client)
    with client.websocket_connect(URL) as ws:
        connection_id = ws.receive_json()["payload"]["connection_id"]
        beat = ws.receive_json()  # interval is 1s in this fixture
    assert beat["type"] == "system.heartbeat"
    assert beat["payload"]["connection_id"] == connection_id


def test_foreign_origin_is_refused_even_with_a_valid_session(env) -> None:
    client, _, _, _ = env
    _sign_in(client)
    _assert_refused(client, headers={"Origin": "https://evil.example"})
    with client.websocket_connect(URL, headers={"Origin": "http://localhost:5173"}) as ws:
        assert ws.receive_json()["type"] == "system.hello"


def test_a_session_revoked_while_connected_is_closed_at_the_next_heartbeat(env) -> None:
    client, repo, clock, _ = env
    _sign_in(client)
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        next(iter(repo.sessions.values())).revoked_at = clock.now()
        with pytest.raises(WebSocketDisconnect) as excinfo:
            ws.receive_json()
    assert excinfo.value.code == 1008


def test_heartbeat_never_extends_the_idle_deadline(env) -> None:
    client, repo, clock, settings = env
    _sign_in(client)
    (stored,) = repo.sessions.values()
    idle_before = stored.idle_expires_at
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        clock.advance(timedelta(seconds=settings.session_idle_ttl_seconds // 2))
        assert ws.receive_json()["type"] == "system.heartbeat"
    assert stored.idle_expires_at == idle_before
    assert stored.last_seen_at == clock.now() - timedelta(
        seconds=settings.session_idle_ttl_seconds // 2
    )


def test_client_disconnect_is_clean(env, caplog) -> None:
    client, _, _, _ = env
    _sign_in(client)
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
    assert any(
        "ws.disconnected" in r.getMessage() or "disconnected" in r.getMessage()
        for r in caplog.records
    )


def test_new_connections_are_refused_once_shutdown_has_begun(env) -> None:
    client, _, _, _ = env
    _sign_in(client)
    client.app.state.shutting_down = True
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect(URL):
            pass
    assert excinfo.value.code == 1013


def test_open_connections_are_registered_and_deregistered(env) -> None:
    client, _, _, _ = env
    _sign_in(client)
    registry = client.app.state.ws_connections
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        assert len(registry) == 1
    # the handler's `finally` runs shortly after the client disconnects
    for _ in range(50):
        if not registry:
            break
        import time

        time.sleep(0.02)
    assert not registry
