"""Live indicators on the SAME authenticated market-data socket (M6.130-M6.131, acceptance 216, 224,
228): subscribe, receive updates for published bars, resubscribe after a reconnect, release.

The real app, the real auth and the real bus; the M4 bar reads are replaced by a fixed loader."""

from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from tests.unit.auth.fakes import PASSWORD, build_auth_app
from tests.unit.indicators.test_incremental_and_quality import market_bars
from tests.unit.marketdata.test_canonical_models import INSTRUMENT
from trading_platform.api import market_ws
from trading_platform.indicators.live import LiveIndicatorHub, LoadedBars
from trading_platform.marketdata.providers.contracts import ProviderEvent

COOKIE = "trading_session_dev"
URL = "/api/v1/ws/market-data"
MIN = 60 * 1_000_000_000
BARS = market_bars(300)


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

    async def loader(*_args):  # type: ignore[no-untyped-def]
        return LoadedBars(list(BARS), [], "build-1")

    hub = LiveIndicatorHub(loader)

    async def instruments(_ws, ids):  # type: ignore[no-untyped-def]
        return {}

    app.dependency_overrides[market_ws.get_instrument_loader] = lambda: instruments
    with TestClient(app) as client:
        # the lifespan has built the real hub; this test swaps in one that reads fixed bars
        app.state.indicator_hub = hub
        app.state.market_data_bus.add_bar_observer(hub.on_bar)
        client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
        yield client, app, hub


def subscribe(chart: str = "chart-1", *instances: dict) -> dict:  # type: ignore[type-arg]
    return {
        "type": "indicator_subscribe",
        "chart_id": chart,
        "instrument_id": str(INSTRUMENT),
        "timeframe": "1m",
        "session_policy": "ALL_PROVIDER",
        "instances": list(instances) or [{"instance_id": "e1", "indicator_id": "ema"}],
    }


def next_bar(minutes: int = 1, **over):  # type: ignore[no-untyped-def]
    last = BARS[-1]
    return replace(
        last,
        bar_start_ns=last.bar_start_ns + minutes * MIN,
        bar_end_ns=last.bar_end_ns + minutes * MIN,
        revision=1,
        **over,
    )


def read_until(ws, kind: str):  # type: ignore[no-untyped-def]
    for _ in range(30):
        message = ws.receive_json()
        if message["type"] == kind:
            return message
    raise AssertionError(f"no {kind} message arrived")


def test_a_chart_subscribes_on_the_market_socket_and_receives_updates(env) -> None:  # type: ignore[no-untyped-def]
    client, app, _ = env
    with client.websocket_connect(URL) as ws:
        assert ws.receive_json()["type"] == "hello"
        ws.send_json(subscribe())
        ack = read_until(ws, "indicator_subscription_ack")
        assert [a["instance_id"] for a in ack["accepted"]] == ["e1"] and ack["rejected"] == []
        app.state.market_data_bus.publish([ProviderEvent(bar=next_bar())])
        update = read_until(ws, "indicator_update")
        assert update["instance_id"] == "e1" and update["indicator_id"] == "ema"
        assert update["chart_id"] == "chart-1" and update["time_ns"] == str(next_bar().bar_start_ns)
        assert update["calculation_revision"] == 1 and update["values"]["value"] is not None
        # the same socket still answers its ordinary protocol
        ws.send_json({"type": "ping"})
        assert read_until(ws, "pong") == {"type": "pong"}


def test_an_instance_the_browser_hides_is_released_and_stops_updating(env) -> None:  # type: ignore[no-untyped-def]
    client, app, hub = env
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_json(
            subscribe(
                "chart-1",
                {"instance_id": "e1", "indicator_id": "ema"},
                {"instance_id": "r1", "indicator_id": "rsi"},
            )
        )
        read_until(ws, "indicator_subscription_ack")
        ws.send_json(
            {"type": "indicator_unsubscribe", "chart_id": "chart-1", "instance_ids": ["r1"]}
        )
        assert read_until(ws, "indicator_unsubscription_ack")["removed"] == ["r1"]
        assert hub.state_count() == 1
        app.state.market_data_bus.publish([ProviderEvent(bar=next_bar())])
        assert read_until(ws, "indicator_update")["instance_id"] == "e1"


def test_a_reconnecting_browser_subscribes_again_and_the_old_connection_left_nothing(env) -> None:  # type: ignore[no-untyped-def]
    client, app, hub = env
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_json(subscribe())
        read_until(ws, "indicator_subscription_ack")
        assert hub.state_count() == 1
    assert hub.state_count() == 0  # the connection ended: its calculations were released
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_json(subscribe("chart-2"))
        ack = read_until(ws, "indicator_subscription_ack")
        assert ack["chart_id"] == "chart-2" and len(ack["accepted"]) == 1
        app.state.market_data_bus.publish([ProviderEvent(bar=next_bar())])
        assert read_until(ws, "indicator_update")["chart_id"] == "chart-2"


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"chart_id": ""}, "chart_id"),
        ({"instrument_id": "nope"}, "instrument_id"),
        ({"timeframe": "7m"}, "timeframe"),
        ({"timeframe": 60}, "timeframe"),
        ({"session_policy": "ALWAYS"}, "session_policy"),
        ({"instances": []}, "instances"),
        ({"instances": "ema"}, "instances"),
        ({"instances": [1]}, "object"),
        (
            {"instances": [{"instance_id": "a", "indicator_id": "ema", "parameters": []}]},
            "parameters",
        ),
        (
            {
                "instances": [
                    {"instance_id": "a", "indicator_id": "ema", "parameters": {"x": {"y": 1}}}
                ]
            },
            "parameters",
        ),
        (
            {"instances": [{"instance_id": "a", "indicator_id": "ema", "source": "banana"}]},
            "source",
        ),
        ({"instances": [{"instance_id": "", "indicator_id": "ema"}]}, "instance_id"),
        ({"instances": [{"instance_id": "a"}]}, "indicator_id"),
    ],
)
def test_a_malformed_subscribe_is_answered_with_what_is_wrong_and_the_socket_lives(
    env,
    change: dict,
    why: str,  # type: ignore[no-untyped-def,type-arg]
) -> None:
    client, _, hub = env
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_json({**subscribe(), **change})
        error = read_until(ws, "error")
        assert error["code"] == "BAD_REQUEST" and why in error["message"]
        assert hub.state_count() == 0
        ws.send_json({"type": "ping"})
        assert read_until(ws, "pong") == {"type": "pong"}


def test_a_bad_unsubscribe_is_refused(env) -> None:  # type: ignore[no-untyped-def]
    client, _, _ = env
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_json({"type": "indicator_unsubscribe", "chart_id": "c", "instance_ids": [1]})
        assert read_until(ws, "error")["code"] == "BAD_REQUEST"


def test_without_the_hub_the_socket_says_so_instead_of_pretending(env) -> None:  # type: ignore[no-untyped-def]
    client, app, _ = env
    app.state.indicator_hub = None
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_json(subscribe())
        assert read_until(ws, "error")["code"] == "UNAVAILABLE"


def test_a_slow_observer_failure_never_stops_the_browsers_receiving_bars(env) -> None:  # type: ignore[no-untyped-def]
    client, app, _ = env
    bus = app.state.market_data_bus

    def broken(_bar) -> None:  # type: ignore[no-untyped-def]
        raise RuntimeError("observer bug")

    bus.add_bar_observer(broken)
    bus.publish([ProviderEvent(bar=next_bar())])  # does not raise


def test_the_price_source_may_travel_inside_the_parameters_as_it_does_for_the_rest_route(
    env,
) -> None:  # type: ignore[no-untyped-def]
    client, app, hub = env
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_json(
            subscribe(
                "chart-1",
                {
                    "instance_id": "e1",
                    "indicator_id": "ema",
                    "parameters": {"length": 5, "source": "HIGH"},
                },
                {
                    "instance_id": "e2",
                    "indicator_id": "ema",
                    "parameters": {"length": 5},
                    "source": "HIGH",
                },
            )
        )
        ack = read_until(ws, "indicator_subscription_ack")
        assert ack["rejected"] == []
        # both spellings are the same calculation: one shared state, two subscribers
        assert hub.state_count() == 1
        assert ack["accepted"][0]["spec_hash"] == ack["accepted"][1]["spec_hash"]
        ws.send_json(
            subscribe(
                "chart-1",
                {"instance_id": "e3", "indicator_id": "ema", "parameters": {"source": "banana"}},
            )
        )
        assert read_until(ws, "error")["code"] == "BAD_REQUEST"


def test_the_socket_asks_the_hub_whether_the_stored_bars_changed_and_the_browser_hears(  # type: ignore[no-untyped-def]
    env, monkeypatch
) -> None:
    client, app, _ = env
    build = {"id": "build-1"}

    async def loader(*_args):  # type: ignore[no-untyped-def]
        return LoadedBars(list(BARS), [], build["id"])

    async def probe(*_args):  # type: ignore[no-untyped-def]
        return build["id"]

    hub = LiveIndicatorHub(loader, probe=probe)
    app.state.indicator_hub = hub
    monkeypatch.setattr(market_ws, "BUILD_CHECK_SECONDS", 0.0)
    with client.websocket_connect(URL) as ws:
        ws.receive_json()
        ws.send_json(subscribe())
        read_until(ws, "indicator_subscription_ack")
        build["id"] = "build-2"  # a backfill or repair stored different bars
        resync = read_until(ws, "indicator_resync")
        assert resync["reason"] == "BUILD_CHANGED" and resync["instance_id"] == "e1"
        assert hub.state_count() == 0
