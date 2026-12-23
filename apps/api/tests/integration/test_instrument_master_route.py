"""``GET /api/v1/instrument-master/sources`` through the real app + auth (health data faked)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.routes import instrument_master
from trading_platform.instruments.config import load_instrument_master_config

CONFIG_PATH = Path(__file__).resolve().parents[4] / "config" / "instrument_master.yaml"
SECRET_WORDS = ("password", "token", "api_key", "secret")


def _entry(source_id: str, health: str) -> dict[str, Any]:
    return {
        "source_id": source_id,
        "mode": "manual" if source_id == "kap_bist_companies" else "automatic",
        "health": health,
        "last_success_at": None,
        "last_checked_at": None,
        "consecutive_failures": 2,
        "last_error": "HTTP 503",
        "record_count": 5,
        "content_sha256": "a" * 64,
        "parser_version": "1",
    }


@pytest.fixture
def client(settings_factory, monkeypatch) -> TestClient:  # type: ignore[no-untyped-def]
    async def fake_health(session: object, config: object, *, now: object) -> list[dict[str, Any]]:
        return [
            _entry("nasdaq_listed", "FAILED"),
            _entry("kap_bist_companies", "STALE"),
            _entry("coinbase_public_products", "NEVER_SYNCED"),
        ]

    monkeypatch.setattr(instrument_master, "list_source_health", fake_health)
    monkeypatch.setattr(
        instrument_master,
        "load_instrument_master_config",
        lambda _path: load_instrument_master_config(CONFIG_PATH),
    )
    app, _, _, _ = build_auth_app(
        settings_factory, session_cookie_name="trading_session_dev", session_cookie_secure=False
    )
    return TestClient(app)


def _sign_in(client: TestClient) -> None:
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})


def test_requires_authentication(client: TestClient) -> None:
    with client:
        assert client.get("/api/v1/instrument-master/sources").status_code == 401


def test_lists_health_with_rights_and_scope_and_no_secrets(client: TestClient) -> None:
    with client:
        _sign_in(client)
        response = client.get("/api/v1/instrument-master/sources")
    assert response.status_code == 200
    sources = {s["source_id"]: s for s in response.json()["sources"]}
    nasdaq = sources["nasdaq_listed"]
    assert nasdaq["health"] == "FAILED" and nasdaq["consecutive_failures"] == 2
    assert nasdaq["rights_note"] and nasdaq["asset_scope"] and nasdaq["last_verified"]
    assert sources["kap_bist_companies"]["health"] == "STALE"
    assert "coinbase_public_products" not in sources  # switched off: not offered
    body = response.text.lower()
    assert not any(word in body for word in SECRET_WORDS)
