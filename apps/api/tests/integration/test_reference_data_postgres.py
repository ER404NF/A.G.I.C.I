"""Reference observations: revisions, as-known-at reads and the API namespace (M4.78, M4.108)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.integration.conftest import Factory
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.dependencies import get_db
from trading_platform.marketdata.db_models import ReferenceObservation, ReferenceSeries
from trading_platform.marketdata.reference import (
    ReferenceRecord,
    read_observations,
    write_observations,
)

T0 = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)


def _record(day: int, value: str, key: str = "EUR_USD") -> ReferenceRecord:
    return ReferenceRecord(
        "ecb",
        key,
        "EUR/USD (ECB reference rate)",
        "DAILY_WORKING_DAY",
        "USD per EUR",
        date(2026, 9, day),
        Decimal(value),
    )


async def _series_id(factory: Factory) -> uuid.UUID:
    async with factory() as session:
        return (await session.execute(select(ReferenceSeries.series_id))).scalar_one()


async def test_first_write_creates_series_and_revision_one(factory: Factory) -> None:
    async with factory() as session:
        outcome = await write_observations(
            session, [_record(18, "1.1734"), _record(21, "1.1741")], now=T0
        )
        await session.commit()
    assert (outcome.new, outcome.revised, outcome.unchanged) == (2, 0, 0)
    async with factory() as session:
        rows = await read_observations(session, await _series_id(factory))
    assert [(r.observation_date.day, r.value, r.revision) for r in rows] == [
        (18, Decimal("1.1734"), 1),
        (21, Decimal("1.1741"), 1),
    ]
    assert all(r.source_available_at is None for r in rows)  # never a guessed publication time


async def test_rewriting_the_same_values_only_moves_last_seen(factory: Factory) -> None:
    async with factory() as session:
        await write_observations(session, [_record(18, "1.1734")], now=T0)
        again = await write_observations(
            session, [_record(18, "1.1734")], now=T0 + timedelta(days=1)
        )
        await session.commit()
        row = (await session.execute(select(ReferenceObservation))).scalar_one()
    assert again.unchanged == 1 and again.new == 0
    assert (
        row.first_seen_at == T0 and row.last_seen_at == T0 + timedelta(days=1) and row.revision == 1
    )


async def test_a_changed_value_adds_a_revision_and_keeps_the_old_one(factory: Factory) -> None:
    async with factory() as session:
        await write_observations(session, [_record(18, "1.1734")], now=T0)
        outcome = await write_observations(
            session, [_record(18, "1.1736")], now=T0 + timedelta(days=2)
        )
        await session.commit()
        count = (
            await session.execute(select(func.count()).select_from(ReferenceObservation))
        ).scalar_one()
        latest = await read_observations(session, await _series_id(factory))
    assert outcome.revised == 1 and count == 2  # both revisions are retained
    assert [(r.value, r.revision) for r in latest] == [(Decimal("1.1736"), 2)]


async def test_as_known_at_returns_what_was_known_then(factory: Factory) -> None:
    async with factory() as session:
        await write_observations(session, [_record(18, "1.1734")], now=T0)
        await write_observations(session, [_record(18, "1.1736")], now=T0 + timedelta(days=2))
        await session.commit()
        sid = await _series_id(factory)
        before = await read_observations(session, sid, as_known_at=T0 - timedelta(hours=1))
        first = await read_observations(session, sid, as_known_at=T0 + timedelta(days=1))
        later = await read_observations(session, sid, as_known_at=T0 + timedelta(days=3))
    assert before == []  # not seen yet
    assert [r.value for r in first] == [Decimal("1.1734")]  # the original value
    assert [r.value for r in later] == [Decimal("1.1736")]


async def test_date_range_filters_are_inclusive(factory: Factory) -> None:
    async with factory() as session:
        await write_observations(session, [_record(d, "1.17") for d in (16, 17, 18, 21)], now=T0)
        await session.commit()
        rows = await read_observations(
            session, await _series_id(factory), start=date(2026, 9, 17), end=date(2026, 9, 18)
        )
    assert [r.observation_date.day for r in rows] == [17, 18]


# -- API --------------------------------------------------------------------------------------
@pytest.fixture
def api(settings_factory, factory: Factory):  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )

    async def real_session() -> AsyncIterator:  # type: ignore[type-arg]
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = real_session
    client = TestClient(app)
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    return client


async def test_the_reference_namespace_lists_series_and_serves_observations(
    api: TestClient, factory: Factory
) -> None:
    async with factory() as session:
        await write_observations(session, [_record(18, "1.1734"), _record(18, "1.1736")], now=T0)
        await write_observations(session, [_record(21, "1.1741", key="EUR_USD")], now=T0)
        await write_observations(session, [_record(21, "1.1741", key="EUR_JPY")], now=T0)
        await session.commit()
    with api:
        listing = api.get("/api/v1/reference-data/series").json()["series"]
        assert [s["series_key"] for s in listing] == ["EUR_JPY", "EUR_USD"]
        assert (
            listing[0]["semantic_kind"] == "REFERENCE"
            and listing[0]["quality"] == "OFFICIAL_REFERENCE"
        )
        assert (
            api.get("/api/v1/reference-data/series?provider_id=us_treasury").json()["series"] == []
        )

        usd = next(s for s in listing if s["series_key"] == "EUR_USD")["series_id"]
        body = api.get(f"/api/v1/reference-data/series/{usd}/observations").json()
        assert [
            (o["observation_date"], o["value"], o["revision"]) for o in body["observations"]
        ] == [
            ("2026-09-18", "1.1736", 2),
            ("2026-09-21", "1.1741", 1),
        ]
        assert body["observations"][0]["source_available_at"] is None
        assert "not market prices" in body["note"]
        assert (
            "open" not in body["observations"][0] and "high" not in body["observations"][0]
        )  # never OHLC

        ranged = api.get(f"/api/v1/reference-data/series/{usd}/observations?start=2026-09-19")
        assert [o["observation_date"] for o in ranged.json()["observations"]] == ["2026-09-21"]


async def test_reference_route_errors(api: TestClient, factory: Factory) -> None:
    async with factory() as session:
        await write_observations(session, [_record(18, "1.17")], now=T0)
        await session.commit()
    sid = await _series_id(factory)
    base = f"/api/v1/reference-data/series/{sid}/observations"
    with api:
        assert (
            api.get(f"/api/v1/reference-data/series/{uuid.uuid4()}/observations").status_code == 404
        )
        assert api.get(f"{base}?start=2026-09-20&end=2026-09-01").status_code == 422
        assert api.get(f"{base}?as_known_at=2026-09-21T12:00:00").status_code == 422  # no zone
        assert api.get(f"{base}?as_known_at=2026-09-22T12:00:00Z").status_code == 200
        api.cookies.clear()
        assert api.get("/api/v1/reference-data/series").status_code == 401
