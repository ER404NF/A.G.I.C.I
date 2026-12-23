"""``WS /api/v1/ws/market-data`` through the real app and auth (M4.69-M4.72, M4.130-M4.131).

Instrument lookups are replaced by an in-memory loader; the auth, origin and lifecycle rules are
the real ones shared with ``/ws/system``.
"""

from __future__ import annotations

import time
import uuid

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tests.unit.auth.fakes import PASSWORD, build_auth_app
from tests.unit.marketdata.test_canonical_models import T0 as NS0
from tests.unit.marketdata.test_canonical_models import _trade, make_bar
from trading_platform.api import market_ws
from trading_platform.instruments.enums import InstrumentType
from trading_platform.marketdata.bus import Channel
from trading_platform.marketdata.providers.contracts import ProviderEvent
from trading_platform.marketdata.providers.resolver import InstrumentContext
from trading_platform.marketdata.ws_resolver import InstrumentSnapshot

COOKIE = "trading_session_dev"
URL = "/api/v1/ws/market-data"
BTC = uuid.UUID(int=77)  # crypto: Coinbase, no credentials needed
AAPL = uuid.UUID(int=1)  # US equity: needs Alpaca (not configured in tests)
DEAD = uuid.UUID(int=3)
FX = uuid.UUID(int=4)

SNAPSHOTS = {
    BTC: InstrumentSnapshot(InstrumentContext(InstrumentType.CRYPTO_SPOT_PAIR), True),
    AAPL: InstrumentSnapshot(InstrumentContext(InstrumentType.EQUITY_COMMON, "XNAS", "US"), True),
    DEAD: InstrumentSnapshot(InstrumentContext(InstrumentType.CRYPTO_SPOT_PAIR), False),
    FX: InstrumentSnapshot(InstrumentContext(InstrumentType.FX_REFERENCE_PAIR), True),
}


@pytest.fixture
def env(settings_factory, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(
        market_ws, "provider_credentials_present", lambda names: {n: False for n in names}
    )
    app, _, _, _ = build_auth_app(
        settings_factory,
        session_cookie_name=COOKIE,
        session_cookie_secure=False,
        app_frontend_origin="http://localhost:5173",
        ws_heartbeat_interval_seconds=1,
    )

    async def loader(_ws, ids):  # type: ignore[no-untyped-def]
        return {i: SNAPSHOTS[i] for i in ids if i in SNAPSHOTS}

    app.dependency_overrides[market_ws.get_instrument_loader] = lambda: loader
    with TestClient(app) as client:
        yield client, app


def _sign_in(client: TestClient) -> None:
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})


def _subscribe(rid: str, *subs: tuple[uuid.UUID, list[str]]) -> dict:  # type: ignore[type-arg]
    return {
        "type": "subscribe",
        "request_id": rid,
        "subscriptions": [{"instrument_id": str(i), "channels": c} for i, c in subs],
    }


def test_anonymous_and_garbage_cookie_connections_are_refused(env) -> None:  # type: ignore[no-untyped-def]
    client, _ = env
    for cookie in (None, "garbage"):
        if cookie:
            client.cookies.set(COOKIE, cookie)
        with pytest.raises(WebSocketDisconnect) as caught:
            with client.websocket_connect(URL):
                pass
        assert caught.value.code == 1008


def test_a_cross_origin_page_is_refused_even_with_a_valid_session(env) -> None:  # type: ignore[no-untyped-def]
    client, _ = env
    _sign_in(client)
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect(URL, headers={"origin": "https://evil.example"}):
            pass
    assert caught.value.code == 1008


def test_hello_ping_and_bad_input_are_handled_without_dropping_the_socket(env) -> None:  # type: ignore[no-untyped-def]
    client, _ = env
    _sign_in(client)
    with client.websocket_connect(URL) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["version"] == 1 and hello["client_id"]
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}
        ws.send_text("ping")
        assert ws.receive_json() == {"type": "pong"}
        ws.send_text("not json")
        assert ws.receive_json()["code"] == "BAD_REQUEST"
        ws.send_json(["a", "list"])
        assert ws.receive_json()["code"] == "BAD_REQUEST"
        ws.send_json({"type": "teleport", "request_id": "x1"})
        unknown = ws.receive_json()
        assert unknown["code"] == "UNKNOWN_TYPE" and unknown["request_id"] == "x1"
        ws.send_json({"type": "ping"})  # still alive
        assert ws.receive_json() == {"type": "pong"}


@pytest.mark.usefixtures("coinbase_on")
def test_subscribe_acks_with_the_server_chosen_source_and_explicit_rejections(env) -> None:  # type: ignore[no-untyped-def]
    client, _ = env
    _sign_in(client)
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_json(
            _subscribe(
                "r1",
                (BTC, ["quote", "trade"]),
                (AAPL, ["quote"]),
                (DEAD, ["quote"]),
                (FX, ["quote"]),
                (uuid.UUID(int=9), ["quote"]),
            )
        )
        ack = ws.receive_json()
    assert ack["type"] == "subscription_ack" and ack["request_id"] == "r1"
    (accepted,) = ack["accepted"]
    assert accepted == {
        "instrument_id": str(BTC),
        "channels": ["quote", "trade"],
        "provider_id": "coinbase_exchange",
        "feed_id": "public_rest",
        "quality": "EXCHANGE_PUBLIC_LIVE",
    }
    reasons = {r["instrument_id"]: r["reason"] for r in ack["rejected"]}
    assert reasons[str(AAPL)] == "SOURCE_NOT_CONFIGURED"  # Alpaca has no credentials here
    assert reasons[str(DEAD)] == "INSTRUMENT_INACTIVE"
    assert reasons[str(FX)] in (
        "SOURCE_UNAVAILABLE",
        "NO_PROVIDER_MAPPING",
    )  # a reference pair has no stream
    assert reasons[str(uuid.UUID(int=9))] == "NO_PROVIDER_MAPPING"


def test_a_browser_cannot_name_a_provider_or_url(env) -> None:  # type: ignore[no-untyped-def]
    client, app = env
    _sign_in(client)
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        bad = _subscribe("r2", (BTC, ["quote"]))
        bad["subscriptions"][0]["provider_url"] = "wss://evil.example"
        ws.send_json(bad)
        error = ws.receive_json()
    assert (
        error["type"] == "error" and error["code"] == "BAD_REQUEST" and error["request_id"] == "r2"
    )
    assert app.state.market_data_bus.refcount(BTC, Channel.QUOTE) == 0


@pytest.mark.usefixtures("coinbase_on")
def test_published_events_reach_only_subscribed_clients_with_string_timestamps(env) -> None:  # type: ignore[no-untyped-def]
    client, app = env
    _sign_in(client)
    bus = app.state.market_data_bus
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_json(_subscribe("r1", (BTC, ["trade"])))
        ws.receive_json()  # ack
        assert bus.refcount(BTC, Channel.TRADE) == 1
        trade = _trade(
            instrument_id=BTC, provider_id="coinbase_exchange", feed_id="ws", event_time_ns=NS0
        )
        bus.publish(
            [
                ProviderEvent(trade=trade),
                ProviderEvent(
                    bar=make_bar(NS0, instrument_id=BTC)
                ),  # not subscribed: not delivered
            ]
        )
        event = ws.receive_json()
    assert event["type"] == "trade" and event["event_time_ns"] == str(NS0)
    assert event["payload"]["price"] == "10.5" and event["provider_id"] == "coinbase_exchange"


def test_disconnect_releases_every_subscription_the_client_held(env) -> None:  # type: ignore[no-untyped-def]
    client, app = env
    _sign_in(client)
    bus = app.state.market_data_bus
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_json(_subscribe("r1", (BTC, ["quote", "trade"])))
        ws.receive_json()
        assert bus.client_count == 1
    deadline = time.time() + 2
    while bus.client_count and time.time() < deadline:
        time.sleep(0.02)
    assert bus.client_count == 0
    assert bus.refcount(BTC, Channel.QUOTE) == 0 and bus.refcount(BTC, Channel.TRADE) == 0


def test_a_lagging_client_is_closed_so_it_can_resync(env) -> None:  # type: ignore[no-untyped-def]
    client, app = env
    _sign_in(client)
    bus = app.state.market_data_bus
    with client.websocket_connect(URL) as ws:
        hello = ws.receive_json()
        ws.send_json(_subscribe("r1", (BTC, ["trade"])))
        ws.receive_json()
        bus._clients[
            hello["client_id"]
        ].disconnect_requested = True  # the bus judged it irrecoverably slow
        with pytest.raises(WebSocketDisconnect) as caught:
            for _ in range(50):
                ws.receive_json()
        assert caught.value.code == 1013


def test_new_connections_are_refused_during_shutdown(env) -> None:  # type: ignore[no-untyped-def]
    client, app = env
    _sign_in(client)
    app.state.shutting_down = True
    with pytest.raises(WebSocketDisconnect) as caught:
        with client.websocket_connect(URL):
            pass
    assert caught.value.code == 1013
