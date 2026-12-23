"""The setup check: states follow presence, no value ever appears, owner only."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.integration.conftest import Factory
from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.dependencies import get_db
from trading_platform.meta import setup_check

SECRET = "sk-should-never-appear-123"


@pytest.fixture
async def client(settings_factory, factory: Factory) -> AsyncIterator[httpx.AsyncClient]:  # type: ignore[no-untyped-def]
    app, repo, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )

    async def _db() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
    owner = next(iter(repo.users.values()))
    assert (await client.get("/api/v1/setup")).status_code == 401
    await client.post("/api/v1/auth/login", json={"email": owner.email, "password": PASSWORD})
    try:
        yield client
    finally:
        await client.aclose()


async def test_each_connection_reports_presence_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        setup_check,
        "provider_credentials_present",
        lambda names: {n: n.startswith("ALPACA") for n in names},
    )
    monkeypatch.setenv("ALPACA_API_KEY_ID", SECRET)
    response = await client.get("/api/v1/setup")
    assert response.status_code == 200 and SECRET not in response.text
    body = response.json()
    states = {item["id"]: item["state"] for item in body["items"]}
    assert states == {
        "instruments": "NEEDS_ACTION",  # this schema has none
        "crypto": "NOT_BUILT",  # no exchange allows it; Coinbase is off by default
        "us_market": "READY",
        "forex": "NEEDS_ACTION",
        "sec_filings": "NEEDS_ACTION",
        "turkey": "NOT_BUILT",
        "broker": "NOT_BUILT",
    }
    assert body["needs_action"] == 3


@pytest.mark.parametrize(
    ("desktop", "coinbase", "state"),
    [(False, False, "NOT_BUILT"), (True, False, "NOT_BUILT"), (False, True, "READY")],
)
async def test_crypto_is_ready_only_where_a_developer_switched_it_on(
    factory: Factory, desktop: bool, coinbase: bool, state: str
) -> None:
    async with factory() as session:
        items = await setup_check.setup_items(session, desktop=desktop, coinbase=coinbase)
    crypto = next(item for item in items if item.connection.id == "crypto")
    assert crypto.state == state
    if state == "NOT_BUILT":
        assert crypto.connection.note and "Not available in this version" in crypto.connection.note
