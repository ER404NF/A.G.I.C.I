"""``GET /api/v1/instruments/search`` through the real app + auth (service faked)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.routes.instruments import get_search_service
from trading_platform.instruments.search import MatchKind, SearchFilters, SearchHit

AS_OF = datetime(2026, 9, 21, 9, 0, tzinfo=UTC)
FORBIDDEN = {
    "last_price",
    "price",
    "day_change",
    "volume",
    "rsi",
    "macd",
    "prediction",
    "expected_return",
    "pnl",
}


class FakeService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, SearchFilters, int]] = []

    async def search(self, query: str, filters: SearchFilters, limit: int) -> list[SearchHit]:
        self.calls.append((query, filters, limit))
        return [
            SearchHit(
                instrument_id=uuid.UUID(int=1),
                primary_symbol="AAPL",
                display_name="Apple Inc.",
                instrument_type="EQUITY_COMMON",
                market_mic="XNAS",
                country_code="US",
                lifecycle_status="ACTIVE",
                provider_count=0,
                test_instrument=False,
                kind=MatchKind.SYMBOL_EXACT,
                score=1050,
            )
        ]

    async def master_as_of(self) -> datetime:
        return AS_OF


def _client(settings_factory) -> tuple[TestClient, FakeService]:  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )
    fake = FakeService()
    app.dependency_overrides[get_search_service] = lambda: fake
    return TestClient(app), fake


def _sign_in(client: TestClient) -> None:
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})


def test_requires_authentication(settings_factory) -> None:  # type: ignore[no-untyped-def]
    client, fake = _client(settings_factory)
    with client:
        assert client.get("/api/v1/instruments/search?q=aapl").status_code == 401
    assert fake.calls == []


def test_returns_the_contract_shape_without_market_data_fields(settings_factory) -> None:  # type: ignore[no-untyped-def]
    client, _ = _client(settings_factory)
    with client:
        _sign_in(client)
        response = client.get("/api/v1/instruments/search?q=aapl")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items", "master_as_of", "next_cursor"}
    item = body["items"][0]
    assert set(item) == {
        "instrument_id",
        "symbol",
        "name",
        "instrument_type",
        "primary_market",
        "status",
        "provider_count",
        "test_instrument",
        "match",
    }
    assert item["match"] == {"kind": "SYMBOL_EXACT"}
    assert item["primary_market"] == {"mic": "XNAS", "country_code": "US"}
    assert body["next_cursor"] is None
    assert not FORBIDDEN & {key.lower() for key in item}


def test_filters_are_parsed_and_normalized(settings_factory) -> None:  # type: ignore[no-untyped-def]
    client, fake = _client(settings_factory)
    with client:
        _sign_in(client)
        response = client.get(
            "/api/v1/instruments/search",
            params={
                "q": "apple",
                "asset_class": "ETF",
                "market_mic": "xnas",
                "country": "us",
                "status": "ACTIVE",
                "include_inactive": "true",
                "include_test": "true",
                "limit": 5,
            },
        )
    assert response.status_code == 200
    query, filters, limit = fake.calls[0]
    assert (query, limit) == ("apple", 5)
    assert filters.market_mic == "XNAS" and filters.country == "US"
    assert filters.include_inactive is True
    assert filters.include_test is True


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"q": ""},
        {"q": "x" * 201},
        {"q": "a", "limit": 0},
        {"q": "a", "limit": 101},
        {"q": "a", "asset_class": "STOCK"},
        {"q": "a", "market_mic": "TOOLONG"},
        {"q": "a", "country": "USA"},
        {"q": "a", "status": "GONE"},
    ],
)
def test_invalid_parameters_are_rejected(settings_factory, params) -> None:  # type: ignore[no-untyped-def]
    client, fake = _client(settings_factory)
    with client:
        _sign_in(client)
        response = client.get("/api/v1/instruments/search", params=params)
    assert response.status_code == 422
    assert fake.calls == []
