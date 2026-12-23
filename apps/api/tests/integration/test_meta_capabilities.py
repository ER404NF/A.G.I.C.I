"""M2.25/M2.52/M2.53: ``GET /api/v1/meta/capabilities`` through the real app,
auth and dependencies (persistence swapped for the in-memory fakes)."""

from __future__ import annotations

import json

import pytest
import yaml
from fastapi.testclient import TestClient

from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.api.routes.meta import get_credential_lookup, list_capabilities

CANARY = "CANARY-secret-7f3a91"


def _client(settings_factory, tmp_path, **kwargs):
    app, repo, _, _ = build_auth_app(
        settings_factory,
        session_cookie_name="trading_session_dev",
        session_cookie_secure=False,
        **kwargs,
    )
    return app, repo


def _sign_in(client: TestClient) -> None:
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})


def test_requires_an_authenticated_owner(settings_factory, tmp_path) -> None:
    app, repo = _client(settings_factory, tmp_path)
    with TestClient(app) as client:
        assert client.get("/api/v1/meta/capabilities").status_code == 401
        _sign_in(client)
        assert client.get("/api/v1/meta/capabilities").status_code == 200
        next(iter(repo.users.values())).is_owner = False
        assert client.get("/api/v1/meta/capabilities").status_code == 403


def test_returns_the_real_registry_as_sanitized_capabilities(settings_factory, tmp_path) -> None:
    app, _ = _client(settings_factory, tmp_path)
    app.dependency_overrides[get_credential_lookup] = lambda: (
        lambda names: {name: name == "FRED_API_KEY" for name in names}
    )
    with TestClient(app) as client:
        _sign_in(client)
        response = client.get("/api/v1/meta/capabilities")

    body = response.json()
    assert set(body) == {"capabilities"}
    by_id = {c["id"]: c for c in body["capabilities"]}
    assert len(by_id) >= 20  # the M0 registry (+ the AI entry)
    for capability in by_id.values():
        assert set(capability) == {
            "id",
            "display_name",
            "category",
            "status",
            "mode",
            "short_description",
            "limitations",
        }
    assert by_id["fred"]["status"] == "configured"  # key "present"
    assert by_id["alpaca_iex"]["status"] == "blocked"  # keys "absent"
    assert "coinbase" not in by_id  # off until its one setting turns it on: not named
    assert by_id["twelve_data"]["status"] == "blocked"  # disabled in the registry
    assert by_id["mkk_kap_prod"]["status"] == "blocked"
    assert by_id["ai_research"]["status"] == "blocked"  # no model key in this configuration
    assert "offline" not in {c["status"] for c in by_id.values()}


def test_coinbase_is_named_only_where_its_setting_is_on(settings_factory, tmp_path) -> None:
    app, _ = _client(settings_factory, tmp_path, market_data_coinbase_enabled=True)
    with TestClient(app) as client:
        _sign_in(client)
        body = client.get("/api/v1/meta/capabilities").json()
    by_id = {c["id"]: c for c in body["capabilities"]}
    assert by_id["coinbase"]["status"] == "available"


def test_the_installed_app_names_only_what_it_uses(settings_factory, tmp_path) -> None:
    (tmp_path / "index.html").write_text("x", encoding="utf-8")
    settings = settings_factory(
        desktop_mode=True,
        desktop_web_root=tmp_path,
        app_host="127.0.0.1",
        app_port=8010,
        app_frontend_origin="http://127.0.0.1:8010",
        market_data_coinbase_enabled=True,
    )
    found = list_capabilities(None, settings, lambda names: dict.fromkeys(names, True))
    by_id = {c.id: c.status for c in found.capabilities}
    assert by_id == {
        "tiingo": "configured",
        "ecb_press": "available",
        "federal_reserve": "available",
        "ai_research": "blocked",
    }


def test_the_ai_entry_says_configured_once_a_model_key_exists(settings_factory, tmp_path) -> None:
    app, _ = _client(settings_factory, tmp_path, nvidia_api_key="nvapi-test-key-1234567890")
    with TestClient(app) as client:
        _sign_in(client)
        response = client.get("/api/v1/meta/capabilities")
    ai = next(c for c in response.json()["capabilities"] if c["id"] == "ai_research")
    assert (
        ai["status"] == "configured" and "no connection has been verified" in ai["limitations"][0]
    )
    assert "nvapi" not in response.text  # the key itself is never in the answer


def test_a_secret_canary_in_configuration_or_environment_never_reaches_the_response(
    settings_factory, tmp_path, monkeypatch
) -> None:
    """M2.53: 'inject a fake secret canary into configuration and assert the
    canary never appears in response JSON.'"""

    registry_file = tmp_path / "sources.yaml"
    registry_file.write_text(
        yaml.safe_dump(
            {
                "sources": [
                    {
                        "id": "leaky",
                        "name": "Leaky Source",
                        "asset_classes": ["us_equity"],
                        "data_types": ["bar"],
                        "cost_tier": "free",
                        "trust_class": "TIER_B_LICENSED_VENDOR",
                        "auth_type": "api_key",
                        "env_vars": ["LEAKY_API_KEY"],
                        "base_urls": {"rest": f"https://api.test/?token={CANARY}"},
                        "limits": {"per_minute": 5},
                        "production_allowed_for_this_project": True,
                        "external_redistribution_allowed": False,
                        "notes": [f"internal note {CANARY}"],
                        "docs": [f"https://docs.test/{CANARY}"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("LEAKY_API_KEY", CANARY)  # the real credential value is the canary too
    app, _ = _client(settings_factory, tmp_path, data_source_config=registry_file)
    with TestClient(app) as client:
        _sign_in(client)
        response = client.get("/api/v1/meta/capabilities")

    assert response.status_code == 200
    assert CANARY not in response.text
    leaky = next(c for c in response.json()["capabilities"] if c["id"] == "leaky")
    assert leaky["status"] == "configured"  # presence is reported, the value never is
    assert "https://" not in response.text


@pytest.mark.parametrize("content", ["not: [valid", "sources: 5"])
def test_a_corrupt_registry_is_a_safe_503_not_a_leak(settings_factory, tmp_path, content) -> None:
    good = tmp_path / "ok.yaml"
    good.write_text("sources: []\n", encoding="utf-8")
    app, _ = _client(settings_factory, tmp_path, data_source_config=good)
    with TestClient(app) as client:
        _sign_in(client)
        good.write_text(content, encoding="utf-8")  # corrupted after startup validation
        response = client.get("/api/v1/meta/capabilities")

    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "SERVICE_UNAVAILABLE"
    assert "yaml" not in json.dumps(error).lower()
    assert str(tmp_path) not in response.text


def test_data_source_metrics_are_owner_only_and_in_the_prometheus_format(
    settings_factory, tmp_path
) -> None:
    from trading_platform.data_sources.metrics import DEFAULT_METRICS, SPECS

    DEFAULT_METRICS.reset()
    DEFAULT_METRICS.request("fred", 200, 12.0)
    DEFAULT_METRICS.error("fred", "timeout")
    app, repo = _client(settings_factory, tmp_path)
    try:
        with TestClient(app) as client:
            assert client.get("/api/v1/meta/data-source-metrics").status_code == 401
            _sign_in(client)
            response = client.get("/api/v1/meta/data-source-metrics")
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/plain; version=0.0.4")
            text = response.text
            for name in SPECS:
                assert f"# TYPE {name} " in text
            assert 'data_provider_requests_total{provider="fred",status="200"} 1' in text
            assert 'data_provider_errors_total{provider="fred",error_type="timeout"} 1' in text
            next(iter(repo.users.values())).is_owner = False
            assert client.get("/api/v1/meta/data-source-metrics").status_code == 403
    finally:
        DEFAULT_METRICS.reset()
