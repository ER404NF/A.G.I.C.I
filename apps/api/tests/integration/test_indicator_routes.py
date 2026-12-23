"""``/api/v1/indicators`` through the real app and auth, with a stub M4 bar source."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.unit.auth.fakes import PASSWORD, build_auth_app
from tests.unit.indicators.test_incremental_and_quality import market_bars
from tests.unit.indicators.test_service import SOURCE, FakeBars
from tests.unit.marketdata.test_canonical_models import INSTRUMENT, MIN, T0
from trading_platform.api.routes.market_data import get_market_data_service

BARS = market_bars(400)


@pytest.fixture
def client_and_stub(settings_factory):  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )
    stub = FakeBars(BARS)
    app.dependency_overrides[get_market_data_service] = lambda: stub
    return TestClient(app), stub


def _sign_in(client: TestClient) -> None:
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})


def body(**changes: object) -> dict[str, object]:
    base: dict[str, object] = {
        "instrument_id": str(INSTRUMENT),
        "timeframe": "1m",
        "start_ns": str(T0 + 300 * MIN),
        "end_ns": str(T0 + 400 * MIN),
        "session_policy": "ALL_PROVIDER",
        "indicators": [
            {"instance_id": "rsi-1", "indicator_id": "rsi", "parameters": {"length": 14}}
        ],
    }
    base.update(changes)
    return base


def test_every_indicator_route_requires_authentication(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, _ = client_and_stub
    with client:
        assert client.get("/api/v1/indicators/registry").status_code == 401
        assert client.get("/api/v1/indicators/registry/rsi").status_code == 401
        assert client.post("/api/v1/indicators/calculate", json=body()).status_code == 401


def test_the_registry_describes_every_algorithm_with_its_defaults(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, _ = client_and_stub
    with client:
        _sign_in(client)
        listing = client.get("/api/v1/indicators/registry").json()
        one = client.get("/api/v1/indicators/registry/macd").json()
        missing = client.get("/api/v1/indicators/registry/hma")
    assert listing["numeric_type"] == "float64" and len(listing["indicators"]) == 15
    assert one["outputs"] == ["macd", "signal", "histogram"]
    assert {p["name"]: p["default"] for p in one["parameters"]} == {
        "fast": 12,
        "slow": 26,
        "signal": 9,
    }
    assert one["minimum_lookback"] == 34 and one["recommended_preroll"] >= 250
    assert one["rendering"]["pane_policy"] == "SEPARATE"
    assert [p["plot_type"] for p in one["rendering"]["plots"]] == ["HISTOGRAM", "LINE", "LINE"]
    assert one["rendering"]["reference_lines"] == [0.0]
    assert missing.status_code == 404


def test_calculate_returns_aligned_points_trimmed_to_the_range(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, stub = client_and_stub
    with client:
        _sign_in(client)
        response = client.post("/api/v1/indicators/calculate", json=body())
    assert response.status_code == 200
    data = response.json()
    assert data["source"] == {
        "provider_id": SOURCE.provider_id,
        "feed_id": SOURCE.feed_id,
        "quality": "FREE_EXCHANGE_LIMITED",
    }
    (series,) = data["series"]
    assert series["algorithm_version"] == "rsi/1" and len(series["spec_hash"]) == 64
    assert len(series["points"]) == 100
    first = series["points"][0]
    assert first["time_ns"] == str(T0 + 300 * MIN) and isinstance(first["time_ns"], str)
    assert isinstance(first["values"]["value"], float) and first["state"] in {"VALID", "REVISED"}
    assert series["warmup"]["bars_required"] == 15 and series["error"] is None
    assert data["numeric_type"] == "float64" and data["input_series_build_id"]
    assert stub.calls[0][0] < T0 + 300 * MIN  # the pre-roll was loaded server side


def test_multi_output_indicators_keep_nulls_where_a_line_does_not_exist_yet(
    client_and_stub,
) -> None:  # type: ignore[no-untyped-def]
    client, _ = client_and_stub
    payload = body(
        start_ns=str(T0),
        end_ns=str(T0 + 40 * MIN),
        indicators=[{"instance_id": "m", "indicator_id": "macd"}],
    )
    with client:
        _sign_in(client)
        series = client.post("/api/v1/indicators/calculate", json=payload).json()["series"][0]
    early = series["points"][28]["values"]
    assert early["macd"] is not None and early["signal"] is None and early["histogram"] is None


def test_invalid_settings_are_a_422_with_per_field_details(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, stub = client_and_stub
    payload = body(
        indicators=[
            {"instance_id": "a", "indicator_id": "rsi", "parameters": {"length": 0}},
            {"instance_id": "b", "indicator_id": "macd", "parameters": {"fast": 30, "slow": 10}},
            {"instance_id": "c", "indicator_id": "nope"},
        ]
    )
    with client:
        _sign_in(client)
        response = client.post("/api/v1/indicators/calculate", json=payload)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["details"]["reason"] == "INDICATOR_PARAMETER_INVALID"
    fields = {(f["instance_id"], f["field"]) for f in error["details"]["fields"]}
    assert fields == {("a", "parameters"), ("b", "parameters"), ("c", "indicator_id")}
    assert stub.calls == []


@pytest.mark.parametrize(
    "change",
    [
        {"timeframe": "7m"},
        {"start_ns": "abc"},
        {"start_ns": "10", "end_ns": "10"},
        {"indicators": []},
        {"provider": "yahoo"},  # a browser can never name a provider
        {"adjustment_mode": "SPLIT_ADJUSTED"},  # the bars are RAW: no other lineage can be claimed
        {"indicators": [{"instance_id": "a", "indicator_id": "rsi", "source": "VOLUME"}]},
    ],
)
def test_bad_requests_are_rejected(client_and_stub, change) -> None:  # type: ignore[no-untyped-def]
    client, _ = client_and_stub
    with client:
        _sign_in(client)
        response = client.post("/api/v1/indicators/calculate", json=body(**change))
    assert response.status_code == 422


def test_a_source_may_come_in_the_parameters_as_in_the_spec_example(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, _ = client_and_stub
    payload = body(
        indicators=[
            {
                "instance_id": "a",
                "indicator_id": "sma",
                "parameters": {"length": 9, "source": "HL2"},
            },
            {"instance_id": "b", "indicator_id": "sma", "parameters": {"length": 9}},
        ]
    )
    with client:
        _sign_in(client)
        series = client.post("/api/v1/indicators/calculate", json=payload).json()["series"]
    assert series[0]["spec_hash"] != series[1]["spec_hash"]  # HL2 vs the default CLOSE


def test_vwap_needs_a_market_whose_sessions_m4_knows(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    from trading_platform.marketdata.calendar import ContinuousCalendar

    client, stub = client_and_stub
    vwap = [{"instance_id": "v", "indicator_id": "vwap"}]
    with client:
        _sign_in(client)
        # no stored sessions for this market: said so, never guessed
        nothing = client.post("/api/v1/indicators/calculate", json=body(indicators=vwap)).json()
        stub.calendar = ContinuousCalendar()
        crypto = client.post(
            "/api/v1/indicators/calculate", json=body(indicators=vwap, session_policy="CONTINUOUS")
        ).json()
    assert "anchors" in nothing["series"][0]["error"] and nothing["series"][0]["points"] == []
    assert crypto["series"][0]["error"] is None and len(crypto["series"][0]["points"]) == 100


def test_vwap_follows_the_stored_session_calendar_and_the_chosen_anchor(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    from datetime import UTC, date, datetime

    from trading_platform.marketdata.calendar import SessionCalendar, SessionRow
    from trading_platform.marketdata.enums import SessionKind

    client, stub = client_and_stub
    # two stored sessions that split the 400 stored minutes in half
    middle = datetime.fromtimestamp((T0 + 200 * MIN) / 1e9, tz=UTC)
    start = datetime.fromtimestamp((T0 - MIN) / 1e9, tz=UTC)
    end = datetime.fromtimestamp((T0 + 401 * MIN) / 1e9, tz=UTC)
    stub.calendar = SessionCalendar(
        [
            SessionRow("US_EQUITY", date(2023, 11, 14), SessionKind.REGULAR, start, middle),
            SessionRow("US_EQUITY", date(2023, 11, 15), SessionKind.REGULAR, middle, end),
        ],
        known_from=date(2023, 11, 1),
        known_to=date(2023, 11, 30),
    )

    def calc(anchor: str) -> list[float | None]:
        vwap = [{"instance_id": "v", "indicator_id": "vwap", "parameters": {"anchor": anchor}}]
        data = client.post("/api/v1/indicators/calculate", json=body(indicators=vwap)).json()
        assert data["series"][0]["error"] is None
        return [p["values"]["value"] for p in data["series"][0]["points"]]

    with client:
        _sign_in(client)
        session, week = calc("SESSION"), calc("WEEK")
    assert len(session) == len(week) == 100
    # the visible range (minutes 300-400) lies in the second session of one week: both anchors
    # restart at the session change, but only WEEK carries the first session's bars over
    assert session != week


def test_no_source_answers_with_the_reason(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    client, stub = client_and_stub
    stub.source = None
    with client:
        _sign_in(client)
        data = client.post("/api/v1/indicators/calculate", json=body()).json()
    assert data["source"] is None and data["unavailable_reason"] == "Alpaca is not configured"
    assert data["series"][0]["points"] == []


def test_an_unknown_instrument_is_404(client_and_stub) -> None:  # type: ignore[no-untyped-def]
    from trading_platform.marketdata.query_service import InstrumentNotFoundError

    client, stub = client_and_stub

    async def missing(*_a, **_k):  # type: ignore[no-untyped-def]
        raise InstrumentNotFoundError("x")

    stub.get_bars = missing  # type: ignore[method-assign]
    with client:
        _sign_in(client)
        response = client.post(
            "/api/v1/indicators/calculate", json=body(instrument_id=str(uuid.uuid4()))
        )
    assert response.status_code == 404
