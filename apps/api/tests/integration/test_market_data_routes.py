"""``/api/v1/market-data`` contract through the real app and auth (service stubbed)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from tests.unit.auth.fakes import PASSWORD, build_auth_app
from tests.unit.marketdata.test_canonical_models import MIN, T0, make_bar
from trading_platform.api.dependencies import get_db
from trading_platform.api.routes.market_data import get_market_data_service
from trading_platform.core.config import get_settings
from trading_platform.marketdata.enums import MarketDataQuality
from trading_platform.marketdata.freshness import DataFreshness
from trading_platform.marketdata.query_service import (
    BarsResult,
    CoverageReport,
    GapInfo,
    InstrumentNotFoundError,
    LatestItem,
    SourceInfo,
)

ID = uuid.UUID(int=1)
SOURCE = SourceInfo("alpaca", "iex", MarketDataQuality.FREE_EXCHANGE_LIMITED)


class StubService:
    def __init__(self) -> None:
        self.bar_calls: list[dict] = []  # type: ignore[type-arg]
        self.missing = False

    async def get_bars(self, instrument_id, **kwargs):  # type: ignore[no-untyped-def]
        self.bar_calls.append({"instrument_id": instrument_id, **kwargs})
        if self.missing:
            raise InstrumentNotFoundError(str(instrument_id))
        bar = replace(
            make_bar(T0),
            open=Decimal("10.10"),
            vwap=None,
            trade_count=None,
        )
        return BarsResult(
            instrument_id,
            kwargs["timeframe_seconds"],
            SOURCE,
            bars=[bar],
            complete=False,
            covered=[(T0, T0 + 5 * MIN)],
            gaps=[GapInfo(T0 + MIN, T0 + 2 * MIN, "UNKNOWN", "OPEN")],
        )

    async def get_latest(self, instrument_ids, **kwargs):  # type: ignore[no-untyped-def]
        if self.missing:
            raise InstrumentNotFoundError("x")
        return [
            LatestItem(i, None, unavailable_reason="Alpaca is not configured")
            for i in instrument_ids
        ] + [
            LatestItem(
                ID,
                SOURCE,
                trade=SimpleNamespace(
                    price=Decimal("187.250"),
                    size=Decimal("0"),
                    event_time_ns=1_700_000_040_123_456_789,
                    received_at_ns=1_700_000_040_223_456_789,
                ),
                freshness=DataFreshness.LIVE,
                age_seconds=1.5,
                freshness_reason="recent",
            )
        ]

    async def get_coverage(self, instrument_id):  # type: ignore[no-untyped-def]
        if self.missing:
            raise InstrumentNotFoundError("x")
        return CoverageReport(
            instrument_id,
            series=[
                {
                    "provider_id": "alpaca",
                    "feed_id": "iex",
                    "data_kind": "bars",
                    "timeframe_seconds": 60,
                    "adjustment_mode": "RAW",
                    "start_ns": T0,
                    "end_ns": T0 + MIN,
                    "quality": "FREE_EXCHANGE_LIMITED",
                    "verified_at": "2026-09-21T12:00:00+00:00",
                }
            ],
            open_gaps=[GapInfo(T0, T0 + MIN, "WS_DISCONNECT", "OPEN")],
        )


@pytest.fixture
def client_and_stub(settings_factory):  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )
    stub = StubService()
    app.dependency_overrides[get_market_data_service] = lambda: stub
    return TestClient(app), stub


def _sign_in(client: TestClient) -> None:
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})


BARS_URL = (
    f"/api/v1/market-data/bars?instrument_id={ID}&timeframe=60"
    "&start=2023-11-14T22:14:00Z&end=2023-11-14T22:20:00Z"
)


def test_every_route_requires_authentication(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, _ = client_and_stub
    with client:
        for url in (
            BARS_URL,
            f"/api/v1/market-data/latest?instrument_ids={ID}",
            f"/api/v1/market-data/coverage/{ID}",
            "/api/v1/market-data/sources",
        ):
            assert client.get(url).status_code == 401, url


def test_bars_serialize_ns_as_strings_and_decimals_exactly(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, stub = client_and_stub
    with client:
        _sign_in(client)
        response = client.get(BARS_URL)
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == {
        "provider_id": "alpaca",
        "feed_id": "iex",
        "quality": "FREE_EXCHANGE_LIMITED",
    }
    bar = body["bars"][0]
    assert bar["bar_start_ns"] == str(T0) and isinstance(bar["bar_start_ns"], str)  # > 2^53
    assert bar["open"] == "10.10" and bar["vwap"] is None and bar["trade_count"] is None
    assert body["coverage"]["complete"] is False
    assert body["coverage"]["covered"] == [[str(T0), str(T0 + 5 * MIN)]]
    assert body["coverage"]["gaps"] == [
        {
            "start_ns": str(T0 + MIN),
            "end_ns": str(T0 + 2 * MIN),
            "reason": "UNKNOWN",
            "status": "OPEN",
        }
    ]
    call = stub.bar_calls[0]
    assert call["timeframe_seconds"] == 60 and call["session_policy"].value == "REGULAR_ONLY"
    assert call["start_ns"] == 1_700_000_040_000_000_000  # 22:14:00Z, exact
    assert call["end_ns"] == call["start_ns"] + 6 * MIN


def test_a_naive_timestamp_is_read_as_utc(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, stub = client_and_stub
    with client:
        _sign_in(client)
        client.get(BARS_URL.replace("Z", ""))
        client.get(BARS_URL)
    assert stub.bar_calls[0]["start_ns"] == stub.bar_calls[1]["start_ns"]


def test_bad_ranges_and_parameters_are_validation_errors(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, stub = client_and_stub
    with client:
        _sign_in(client)
        reversed_range = client.get(
            f"/api/v1/market-data/bars?instrument_id={ID}&timeframe=60&start=2023-11-14T23:00:00Z&end=2023-11-14T22:00:00Z"
        )
        assert reversed_range.status_code == 422
        assert reversed_range.json()["error"]["code"] == "VALIDATION_ERROR"
        assert client.get(BARS_URL.replace("timeframe=60", "timeframe=0")).status_code == 422
        assert client.get(BARS_URL + "&limit=999999").status_code == 422
        assert client.get(BARS_URL + "&session_policy=NOPE").status_code == 422
        assert client.get(BARS_URL.replace(str(ID), "not-a-uuid")).status_code == 422
    assert stub.bar_calls == []


def test_unknown_instruments_are_404(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, stub = client_and_stub
    stub.missing = True
    with client:
        _sign_in(client)
        for url in (
            BARS_URL,
            f"/api/v1/market-data/latest?instrument_ids={ID}",
            f"/api/v1/market-data/coverage/{ID}",
        ):
            response = client.get(url)
            assert (
                response.status_code == 404
                and response.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
            )


def test_latest_keeps_zero_distinct_from_missing_and_exposes_age_and_source(
    client_and_stub,
) -> None:  # type: ignore[no-untyped-def]
    client, _ = client_and_stub
    other = uuid.UUID(int=2)
    with client:
        _sign_in(client)
        response = client.get(
            f"/api/v1/market-data/latest?instrument_ids={other}&instrument_ids={other}"
        )
    assert response.status_code == 200
    unavailable, live = response.json()["items"]
    assert (
        unavailable["source"] is None
        and unavailable["unavailable_reason"] == "Alpaca is not configured"
    )
    assert (
        unavailable["quote"] is None
        and unavailable["trade"] is None
        and unavailable["age_seconds"] is None
    )
    assert live["trade"]["size"] == "0" and live["trade"]["price"] == "187.250"  # zero stays zero
    assert live["trade"]["event_time_ns"] == "1700000040123456789"  # no float rounding
    assert live["quote"] is None and live["bar"] is None
    assert (
        live["freshness"] == "LIVE"
        and live["age_seconds"] == 1.5
        and live["source"]["provider_id"] == "alpaca"
    )


def test_latest_requires_at_least_one_id(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, _ = client_and_stub
    with client:
        _sign_in(client)
        assert client.get("/api/v1/market-data/latest").status_code == 422


def test_coverage_says_it_is_not_completeness(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, _ = client_and_stub
    with client:
        _sign_in(client)
        body = client.get(f"/api/v1/market-data/coverage/{ID}").json()
    assert body["series"][0]["start_ns"] == str(T0) and body["series"][0]["timeframe_seconds"] == 60
    assert body["open_gaps"][0]["reason"] == "WS_DISCONNECT"
    assert "not completeness" in body["note"]


def test_sources_report_policy_and_only_a_boolean_for_credentials(
    client_and_stub, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    from trading_platform.api.routes import market_data

    monkeypatch.setattr(
        market_data, "provider_credentials_present", lambda names: {n: True for n in names}
    )
    client, _ = client_and_stub
    with client:
        _sign_in(client)
        response = client.get("/api/v1/market-data/sources")
    assert response.status_code == 200
    body = response.json()
    sources = {s["provider_id"]: s for s in body["sources"]}
    assert body["deployment_mode"] == "LOCAL_PERSONAL"
    assert sources["alpaca"]["configured"] is True and sources["yahoo_yfinance"]["enabled"] is False
    assert "coinbase_exchange" not in sources  # switched off: not offered
    assert "PAPER_EXECUTION" not in {p for s in sources.values() for p in s["allowed_purposes"]}
    assert (
        sources["ecb"]["quality"] == "OFFICIAL_REFERENCE" and sources["ecb"]["configured"] is None
    )
    text = response.text.lower()
    assert not any(word in text for word in ("secret", "api_key", "token", "password"))


LIVE_STATUS = {
    "owner": True,
    "lease_lost": False,
    "lease_losses": 0,
    "lease_error": None,
    "browser_clients": 2,
    "unrouted_subscriptions": 1,
    "unconfigured": {"alpaca": "Alpaca keys are not configured (ALPACA_API_KEY_ID not set)"},
    "providers": [
        {
            "provider_id": "coinbase_exchange",
            "feed_id": "ws",
            "state": "CONNECTED",
            "halted": None,
            "wanted_instruments": 3,
            "subscribed": ["BTC-USD", "ETH-USD"],
            "snapshot_only": ["SOL-USD"],
            "unmapped_instruments": 0,
            "app_max": 2,
            "provider_max": 2,
            "sessions_started": 1,
            "last_message_age_seconds": 0.4,
            "last_error": None,
            "messages": 120,
            "events": 118,
            "quarantined": 0,
            "reconnects": 0,
        }
    ],
}


def test_live_status_needs_the_owner(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, _ = client_and_stub
    with client:
        assert client.get("/api/v1/market-data/live-status").status_code == 401


def test_live_status_says_so_when_there_is_no_runtime(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, _ = client_and_stub
    with client:
        _sign_in(client)
        body = client.get("/api/v1/market-data/live-status").json()
    assert body["enabled"] is False and body["owner"] is False and body["providers"] == []


def test_live_status_reports_each_provider_and_what_is_missing(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, _ = client_and_stub
    with client:
        client.app.state.live_runtime = SimpleNamespace(status=lambda: LIVE_STATUS)  # after startup
        _sign_in(client)
        response = client.get("/api/v1/market-data/live-status")
    assert response.status_code == 200
    body = response.json()
    assert body["enabled"] is True and body["owner"] is True and body["browser_clients"] == 2
    assert body["unconfigured"]["alpaca"].startswith("Alpaca keys are not configured")
    (provider,) = body["providers"]
    assert provider["state"] == "CONNECTED" and provider["snapshot_only"] == ["SOL-USD"]
    assert provider["messages"] == 120 and provider["flush_failures"] == 0  # absent counters are 0
    assert "secret" not in response.text.lower() and "apca" not in response.text.lower()
    assert body["gap_repair"] is None  # this runtime reports no scanner


def test_live_status_reports_the_gap_repair_scanner(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, _ = client_and_stub
    status = {**LIVE_STATUS, "gap_repair": {"scans": 4, "enqueued": 2, "last_error": "OSError"}}
    with client:
        client.app.state.live_runtime = SimpleNamespace(status=lambda: status)
        _sign_in(client)
        body = client.get("/api/v1/market-data/live-status").json()
    assert body["gap_repair"] == {"scans": 4, "enqueued": 2, "last_error": "OSError"}


@pytest.mark.usefixtures("coinbase_on")
def test_live_status_serves_exactly_what_the_real_runtime_reports(  # type: ignore[no-untyped-def]
    client_and_stub, settings_factory, no_alpaca_keys
) -> None:
    """The fake statuses above are hand-written; this one is the real runtime's own, so a key the
    runtime adds and the response model does not know turns into a failure here, not a 500 later."""

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from trading_platform.marketdata.bus import MarketDataBus
    from trading_platform.marketdata.live_wiring import build_live_runtime

    class Refuses:
        def resolve(self, instrument_id: object, channel: object) -> object:
            raise AssertionError("not used")

    engine = create_async_engine("postgresql+psycopg://nobody@127.0.0.1:1/none")  # never opened
    runtime = build_live_runtime(
        settings_factory(),
        engine=engine,
        session_factory=async_sessionmaker(engine),
        bus=MarketDataBus(resolver=Refuses()),  # type: ignore[arg-type]
    )
    client, _ = client_and_stub
    with client:
        client.app.state.live_runtime = runtime
        _sign_in(client)
        response = client.get("/api/v1/market-data/live-status")
    assert response.status_code == 200
    body = response.json()
    assert body["gap_repair"] == {"scans": 0, "enqueued": 0, "last_error": None}
    assert [p["provider_id"] for p in body["providers"]] == ["coinbase_exchange"]
    assert set(body) == {
        "enabled",
        "owner",
        "lease_lost",
        "lease_losses",
        "lease_error",
        "browser_clients",
        "unrouted_subscriptions",
        "unconfigured",
        "gap_repair",
        "providers",
    }


def test_prices_are_never_left_in_a_browsers_disk_cache(settings_factory) -> None:  # type: ignore[no-untyped-def]
    # every route that can serve a price is given its service by this one dependency
    app = FastAPI()
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[get_settings] = lambda: settings_factory()

    @app.get("/x")
    def route(_service: Annotated[object, Depends(get_market_data_service)]) -> str:
        return "a price"

    assert TestClient(app).get("/x").headers["cache-control"] == "no-store"
