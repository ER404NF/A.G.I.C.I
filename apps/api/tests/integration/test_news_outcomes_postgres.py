"""How price responded to an event, through the real route and real PostgreSQL (M9.24).

The bars come from a stub of the market-data service (what is under test is the route: the
anchor, the window it asks for, the numbers it derives, and what it says when it cannot). The
rules under test: every number is anchored at the moment the system first knew of the event; a
missing source or bars is said, not zero; the response says whether the event is tied to the
instrument; and nothing is available without the owner or for something that does not exist.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.integration.conftest import Factory
from tests.integration.test_news_entity_resolution_postgres import (
    ACTION,
    T0,
    headline,
    register,
    registry,
    run,
)
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from tests.unit.marketdata.test_canonical_models import make_bar
from trading_platform.api.dependencies import get_db
from trading_platform.api.routes.market_data import get_market_data_service
from trading_platform.fundamentals.ingestion.raw_store import RawArtifactStore
from trading_platform.marketdata.enums import MarketDataQuality, SessionPolicy
from trading_platform.marketdata.query_service import BarsResult, SourceInfo

NS = 1_000_000_000
MIN = 60 * NS
SOURCE = SourceInfo("alpaca", "iex", MarketDataQuality.FREE_EXCHANGE_LIMITED)
ANCHOR_NS = int(T0.timestamp()) * NS


def bars_from(
    first_ns: int, count: int, *, start: float = 100.0, step: float = 0.1, volume: float = 10
):  # type: ignore[no-untyped-def]
    out = []
    for i in range(count):
        price = round(start + step * i, 6)
        close = round(price + step, 6)
        out.append(
            make_bar(
                first_ns + i * MIN,
                open=Decimal(str(price)),
                high=Decimal(str(close)),
                low=Decimal(str(price)),
                close=Decimal(str(close)),
                volume=Decimal(str(volume)),
                vwap=None,
                trade_count=None,
            )
        )
    return out


class StubMarket:
    def __init__(self) -> None:
        self.calls: list[dict] = []  # type: ignore[type-arg]
        self.bars: list = []  # type: ignore[type-arg]
        self.source: SourceInfo | None = SOURCE
        self.truncated = False

    async def get_bars(self, instrument_id, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append({"instrument_id": instrument_id, **kwargs})
        result = BarsResult(instrument_id, kwargs["timeframe_seconds"], self.source)
        if self.source is None:
            result.unavailable_reason = "no 60s bars from alpaca are stored for this instrument yet"
            return result
        result.bars = list(self.bars)
        result.truncated = self.truncated
        return result


@pytest.fixture
def store(tmp_path: Path) -> RawArtifactStore:
    return RawArtifactStore(tmp_path / "raw")


@pytest.fixture
def env(settings_factory, factory: Factory):  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )

    async def real_session() -> AsyncIterator:  # type: ignore[type-arg]
        async with factory() as session:
            yield session

    stub = StubMarket()
    app.dependency_overrides[get_db] = real_session
    app.dependency_overrides[get_market_data_service] = lambda: stub
    client = TestClient(app)
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    return client, stub


async def world(factory: Factory, store: RawArtifactStore):  # type: ignore[no-untyped-def]
    ids = await registry(factory)
    await register(factory, issuer=ids.acme_issuer, name="Acme Robotics Inc.")
    event_id = await headline(factory, store, f"{ACTION} against Acme Robotics Inc.", 1)
    await run(factory, T0 + timedelta(minutes=1))
    return ids, event_id


def url(event_id, instrument_id, extra: str = "") -> str:  # type: ignore[no-untyped-def]
    return f"/api/v1/events/{event_id}/price-outcomes?instrument_id={instrument_id}{extra}"


async def test_the_numbers_are_anchored_at_the_moment_the_system_first_knew_of_the_event(
    env,
    factory: Factory,
    store: RawArtifactStore,  # type: ignore[no-untyped-def]
) -> None:
    client, stub = env
    ids, event_id = await world(factory, store)
    # bars from the minute the event was known, with volume quiet before it and loud after
    stub.bars = [
        *bars_from(ANCHOR_NS - 24 * 60 * MIN, 24 * 60, start=90.0, volume=10 / 60 * 60),
        *bars_from(ANCHOR_NS, 24 * 60, start=100.0, volume=50),
    ]
    with client:
        body = client.get(url(event_id, ids.acme_stock)).json()
    assert body["event_id"] == str(event_id) and body["instrument_id"] == str(ids.acme_stock)
    assert body["anchor"] == T0.isoformat().replace("+00:00", "Z")
    assert body["timeframe_seconds"] == 60 and body["bars_used"] == 48 * 60
    assert body["source"] == {
        "provider_id": "alpaca",
        "feed_id": "iex",
        "quality": "FREE_EXCHANGE_LIMITED",
    }
    assert body["unavailable_reason"] is None and body["bars_truncated"] is False
    assert body["entry"]["start"] == T0.isoformat().replace("+00:00", "Z")
    assert body["entry"]["price"] == "100" and body["entry"]["delay_seconds"] == 0
    returns = {h["label"]: h["result"]["value"] for h in body["horizons"]}
    assert returns["+1m"] == pytest.approx(0.1 / 100.0)
    assert returns["+1h"] == pytest.approx(6.0 / 100.0)
    assert returns["+1d"] == pytest.approx(144.0 / 100.0)
    one_hour = next(h for h in body["horizons"] if h["label"] == "+1h")
    assert one_hour["seconds"] == 3600
    assert one_hour["price_at"] == (T0 + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    excursion = body["excursion"]
    assert (
        excursion["max_favorable"]["value"] == pytest.approx(1.44) and excursion["complete"] is True
    )
    assert excursion["max_adverse"]["value"] == pytest.approx(0.0)
    assert body["volume_response"]["ratio"]["value"] == pytest.approx(3000 / 600)
    assert body["volume_response"]["baseline_windows"] == 24
    assert body["volatility_response"]["ratio"]["value"] is not None  # a ramp still moves a little
    assert body["volatility_response"]["baseline_windows"] == 24
    assert len(body["definitions"]) >= 4 and "not a forecast" in " ".join(body["definitions"])


async def test_the_route_asks_for_a_day_before_and_most_of_a_week_after_on_the_canonical_instrument(
    env,
    factory: Factory,
    store: RawArtifactStore,  # type: ignore[no-untyped-def]
) -> None:
    client, stub = env
    ids, event_id = await world(factory, store)
    with client:
        client.get(url(event_id, ids.acme_stock, "&timeframe_seconds=300"))
        client.get(url(event_id, ids.acme_stock, "&session_policy=ALL_PROVIDER"))
    first, second = stub.calls
    assert first["instrument_id"] == ids.acme_stock and first["timeframe_seconds"] == 300
    assert first["start_ns"] == ANCHOR_NS - 24 * 3600 * NS
    assert first["end_ns"] == ANCHOR_NS + 8 * 86400 * NS
    assert first["session_policy"] is SessionPolicy.REGULAR_ONLY and first["limit"] == 20000
    assert (
        second["timeframe_seconds"] == 60 and second["session_policy"] is SessionPolicy.ALL_PROVIDER
    )


async def test_news_known_over_a_closed_market_is_entered_at_the_next_open_and_says_how_late(
    env,
    factory: Factory,
    store: RawArtifactStore,  # type: ignore[no-untyped-def]
) -> None:
    client, stub = env
    ids, event_id = await world(factory, store)
    stub.bars = bars_from(ANCHOR_NS + 3 * 24 * 60 * MIN, 100)  # the market reopens three days later
    with client:
        body = client.get(url(event_id, ids.acme_stock)).json()
    assert body["entry"]["delay_seconds"] == 3 * 86400
    assert body["entry"]["start"] == (T0 + timedelta(days=3)).isoformat().replace("+00:00", "Z")


async def test_without_a_source_or_bars_every_number_says_why_and_none_is_zero(
    env,
    factory: Factory,
    store: RawArtifactStore,  # type: ignore[no-untyped-def]
) -> None:
    client, stub = env
    ids, event_id = await world(factory, store)
    stub.source = None
    with client:
        none_stored = client.get(url(event_id, ids.acme_stock)).json()
        stub.source = SOURCE
        stub.bars = []
        empty = client.get(url(event_id, ids.acme_stock)).json()
    assert none_stored["source"] is None
    assert "no 60s bars" in none_stored["unavailable_reason"]
    for body in (none_stored, empty):
        assert body["entry"] is None and body["entry_reason"] == "NO_BAR_AFTER_EVENT"
        assert all(h["result"]["value"] is None for h in body["horizons"])
        assert body["excursion"] is None
        assert body["volume_response"]["ratio"]["value"] is None


async def test_it_says_when_the_bars_were_cut_short(
    env,
    factory: Factory,
    store: RawArtifactStore,  # type: ignore[no-untyped-def]
) -> None:
    client, stub = env
    ids, event_id = await world(factory, store)
    stub.bars = bars_from(ANCHOR_NS, 30)
    stub.truncated = True
    with client:
        body = client.get(url(event_id, ids.acme_stock)).json()
    assert body["bars_truncated"] is True and body["bars_used"] == 30


async def test_a_merged_instruments_old_id_is_measured_on_the_instrument_it_became(
    env,
    factory: Factory,
    store: RawArtifactStore,  # type: ignore[no-untyped-def]
) -> None:
    from trading_platform.instruments.models import InstrumentRedirect

    client, stub = env
    ids, event_id = await world(factory, store)
    old = uuid.uuid4()
    async with factory() as session:
        session.add(
            InstrumentRedirect(
                old_instrument_id=old, new_instrument_id=ids.acme_stock, reason="merged"
            )
        )
        await session.commit()
    stub.bars = bars_from(ANCHOR_NS, 10)
    with client:
        body = client.get(url(event_id, old)).json()
    assert body["instrument_id"] == str(ids.acme_stock)  # the one it became
    assert stub.calls[-1]["instrument_id"] == ids.acme_stock
    assert body["event_is_linked_to_instrument"] is True


async def test_it_says_whether_the_event_is_tied_to_the_instrument_it_is_measured_against(
    env,
    factory: Factory,
    store: RawArtifactStore,  # type: ignore[no-untyped-def]
) -> None:
    client, stub = env
    ids, event_id = await world(factory, store)
    stub.bars = bars_from(ANCHOR_NS, 10)
    with client:
        tied = client.get(url(event_id, ids.acme_stock)).json()
        issuer_route = client.get(url(event_id, ids.cat_stock)).json()
    assert tied["event_is_linked_to_instrument"] is True  # through its issuer
    assert issuer_route["event_is_linked_to_instrument"] is False  # measured, but not about it


async def test_it_refuses_what_does_not_exist_or_makes_no_sense_and_needs_the_owner(
    env,
    factory: Factory,
    store: RawArtifactStore,
    settings_factory,  # type: ignore[no-untyped-def]
) -> None:
    client, _stub = env
    ids, event_id = await world(factory, store)
    with client:
        assert client.get(url(uuid.uuid4(), ids.acme_stock)).status_code == 404
        assert client.get(url(event_id, uuid.uuid4())).status_code == 404
        assert client.get(f"/api/v1/events/{event_id}/price-outcomes").status_code == 422
        assert client.get(url(event_id, ids.acme_stock, "&timeframe_seconds=0")).status_code == 422
        assert (
            client.get(url(event_id, ids.acme_stock, "&timeframe_seconds=604801")).status_code
            == 422
        )
        assert (
            client.get(url(event_id, ids.acme_stock, "&session_policy=ANYTIME")).status_code == 422
        )
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )
    with TestClient(app) as anonymous:
        assert anonymous.get(url(event_id, ids.acme_stock)).status_code == 401
