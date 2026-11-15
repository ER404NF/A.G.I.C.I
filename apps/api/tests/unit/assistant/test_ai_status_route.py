"""GET /api/v1/ai/status: whether a model is configured, never the key (M10.1, M10.5)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.unit.auth.fakes import PASSWORD, build_auth_app

URL = "/api/v1/ai/status"
KEY = "nvapi-super-secret-key-1234567890"


def signed_in(settings_factory, **settings):  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(
        settings_factory,
        session_cookie_name="trading_session_dev",
        session_cookie_secure=False,
        **settings,
    )
    client = TestClient(app)
    login = client.post(
        "/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    return client


def test_with_no_key_the_assistant_is_not_configured(settings_factory) -> None:  # type: ignore[no-untyped-def]
    client = signed_in(settings_factory)
    response = client.get(URL)
    assert response.status_code == 200
    assert response.json() == {"configured": False, "model": None}


def test_with_a_key_it_is_configured_and_names_the_fast_model(settings_factory) -> None:  # type: ignore[no-untyped-def]
    client = signed_in(settings_factory, nvidia_api_key=KEY, ai_model="main-model")
    assert client.get(URL).json() == {"configured": True, "model": "main-model"}
    other = signed_in(
        settings_factory, nvidia_api_key=KEY, ai_model="main-model", ai_model_fast="fast-model"
    )
    assert other.get(URL).json() == {"configured": True, "model": "fast-model"}


def test_the_key_is_never_in_the_answer(settings_factory) -> None:  # type: ignore[no-untyped-def]
    client = signed_in(settings_factory, nvidia_api_key=KEY)
    response = client.get(URL)
    assert KEY not in response.text and "nvapi" not in response.text
    assert set(response.json()) == {"configured", "model"}


def test_the_scripted_provider_is_never_a_configured_model(settings_factory) -> None:  # type: ignore[no-untyped-def]
    client = signed_in(settings_factory, nvidia_api_key=KEY, ai_provider="fake")
    assert client.get(URL).json() == {"configured": False, "model": None}


def test_a_blank_key_is_no_key(settings_factory) -> None:  # type: ignore[no-untyped-def]
    client = signed_in(settings_factory, nvidia_api_key="   ")
    assert client.get(URL).json()["configured"] is False


def test_it_needs_a_signed_in_owner(settings_factory) -> None:  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(settings_factory, nvidia_api_key=KEY)
    assert TestClient(app).get(URL).status_code == 401
