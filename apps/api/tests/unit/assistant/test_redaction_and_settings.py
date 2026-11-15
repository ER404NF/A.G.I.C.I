"""M10.5: the credential stays server-side. Redaction, the AI settings group, the factory, and the
two places a key must never appear: an API response and the browser bundle's source."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from tests.unit.auth.fakes import PASSWORD, build_auth_app
from trading_platform.assistant.providers.base import (
    ChatMessage,
    LLMRequest,
    ProviderError,
    ProviderErrorCode,
)
from trading_platform.assistant.providers.factory import build_provider
from trading_platform.assistant.providers.fake import ScriptedProvider
from trading_platform.assistant.providers.nvidia_nim import NvidiaNimProvider
from trading_platform.assistant.redaction import REDACTED, redact, safe_headers

REPO_ROOT = Path(__file__).resolve().parents[5]
KEY = "nvapi-CANARY0123456789abcdef"


# -- redaction ----------------------------------------------------------------------------------
class TestRedact:
    def test_a_known_secret_is_replaced_everywhere_it_appears(self) -> None:
        assert redact("a SECRET123 b SECRET123", ["SECRET123"]) == f"a {REDACTED} b {REDACTED}"

    def test_the_longer_secret_wins_when_one_contains_the_other(self) -> None:
        assert redact("token-abcdef-long", ["abcdef", "token-abcdef-long"]) == REDACTED

    def test_secrets_too_short_to_be_one_are_left_alone(self) -> None:
        assert redact("a 12345 b", ["12345"]) == "a 12345 b"
        assert redact("a 123456 b", ["123456"]) == f"a {REDACTED} b"

    @pytest.mark.parametrize(
        "text",
        [
            "Authorization: Bearer abc123DEF456ghi",
            "bearer abc123DEF456ghi",
            "BEARER abc123DEF456ghi",
        ],
    )
    def test_a_bearer_credential_is_masked_whatever_its_case(self, text: str) -> None:
        out = redact(text)
        assert "abc123DEF456ghi" not in out and REDACTED in out

    def test_a_short_bearer_word_is_not_mistaken_for_a_credential(self) -> None:
        assert redact("bearer of news") == "bearer of news"

    def test_the_shape_of_an_nvidia_key_is_masked_even_when_unknown(self) -> None:
        assert redact(f"key={KEY}!") == f"key={REDACTED}!"
        assert redact("nvapi-short") == "nvapi-short"  # too short to be a key

    def test_ordinary_text_is_untouched(self) -> None:
        assert redact("The Federal Reserve held rates.") == "The Federal Reserve held rates."

    def test_headers_that_carry_credentials_are_masked(self) -> None:
        headers = {
            "Authorization": "Bearer x",
            "x-api-key": "y",
            "Api-Key": "k",
            "Cookie": "z",
            "SET-COOKIE": "z",
            "Proxy-Authorization": "p",
            "Accept": "application/json",
        }
        masked = safe_headers(headers)
        assert masked["Accept"] == "application/json"
        assert all(masked[k] == REDACTED for k in headers if k != "Accept")
        assert headers["Authorization"] == "Bearer x"  # the input is not changed


# -- the settings -------------------------------------------------------------------------------
class TestAiSettings:
    def test_defaults_name_the_hosted_endpoint_and_no_key(self, settings_factory) -> None:  # type: ignore[no-untyped-def]
        ai = settings_factory().ai
        assert ai.provider == "nvidia_nim"
        assert ai.base_url == "https://integrate.api.nvidia.com/v1"
        assert ai.api_key is None and ai.request_timeout_seconds == 120.0

    def test_fast_and_deep_models_default_to_the_main_one(self, settings_factory) -> None:  # type: ignore[no-untyped-def]
        ai = settings_factory(ai_model="vendor/model-a").ai
        assert (ai.model, ai.model_fast, ai.model_deep) == ("vendor/model-a",) * 3

    def test_they_can_differ(self, settings_factory) -> None:  # type: ignore[no-untyped-def]
        ai = settings_factory(ai_model="a/b", ai_model_fast="a/fast", ai_model_deep="a/deep").ai
        assert (ai.model, ai.model_fast, ai.model_deep) == ("a/b", "a/fast", "a/deep")

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_a_blank_key_is_no_key(self, settings_factory, blank: str) -> None:  # type: ignore[no-untyped-def]
        assert settings_factory(nvidia_api_key=blank).ai.api_key is None

    def test_the_key_is_kept_and_can_be_read_only_on_purpose(self, settings_factory) -> None:  # type: ignore[no-untyped-def]
        key = settings_factory(nvidia_api_key=KEY).ai.api_key
        assert key is not None and key.get_secret_value() == KEY

    def test_the_key_is_in_no_printed_form(self, settings_factory) -> None:  # type: ignore[no-untyped-def]
        settings = settings_factory(nvidia_api_key=KEY)
        shown = [
            repr(settings),
            str(settings),
            repr(settings.ai),
            str(settings.ai),
            settings.model_dump_json(),
            json.dumps(settings.model_dump(mode="json")),
            settings.ai.model_dump_json(),
        ]
        assert all(KEY not in text for text in shown)

    def test_the_key_does_not_reach_a_log_line_from_the_settings_object(
        self,
        settings_factory,
        caplog: pytest.LogCaptureFixture,  # type: ignore[no-untyped-def]
    ) -> None:
        settings = settings_factory(nvidia_api_key=KEY)
        with caplog.at_level(logging.DEBUG):
            logging.getLogger("t").info("settings: %s %r", settings.ai, settings)
        assert KEY not in caplog.text

    def test_the_fake_provider_is_not_allowed_in_production(self, settings_factory) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(ValidationError, match="not production"):
            settings_factory(app_env="production", ai_provider="fake", session_cookie_secure=True)

    @pytest.mark.parametrize("env", ["development", "test"])
    def test_the_fake_provider_is_allowed_for_development_and_tests(
        self, settings_factory, env: str
    ) -> None:  # type: ignore[no-untyped-def]
        assert settings_factory(app_env=env, ai_provider="fake").ai.provider == "fake"

    def test_an_unknown_provider_is_refused(self, settings_factory) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(ValidationError):
            settings_factory(ai_provider="openai")

    @pytest.mark.parametrize(
        "url",
        [
            "http://integrate.api.nvidia.com/v1",
            "ftp://example.com/v1",
            "https://user:pw@example.com/v1",
            "https://example.com/v1?key=1",
            "https:///v1",
            "http://example.com:8000/v1",
        ],
    )
    def test_a_base_url_that_could_leak_or_downgrade_is_refused(
        self, settings_factory, url: str
    ) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(ValidationError, match="AI_BASE_URL"):
            settings_factory(ai_base_url=url)

    @pytest.mark.parametrize(
        "url", ["http://localhost:8000/v1", "http://127.0.0.1:8000/v1", "https://example.com/v1"]
    )
    def test_https_or_a_local_server_is_accepted(self, settings_factory, url: str) -> None:  # type: ignore[no-untyped-def]
        assert settings_factory(ai_base_url=url).ai.base_url == url

    @pytest.mark.parametrize(
        "model",
        [" a/b", "a/b ", "a b", "  ", "", "a\tb", "a\nb", "/a", "-a", "a" * 201, "a;b", "a$b"],
    )
    def test_a_model_identifier_that_is_not_one_is_refused(
        self, settings_factory, model: str
    ) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(ValidationError, match="AI_MODEL"):
            settings_factory(ai_model=model)

    @pytest.mark.parametrize(
        "model",
        [
            "nvidia/nemotron-3.5-lightning-30b-a3b",
            "meta/llama-3.2-3b-instruct",
            "vendor/name:tag",
            "plain",
            "a" * 200,
            "org/model@2026-01-01",
            "a+b_c.d",
        ],
    )
    def test_ordinary_model_identifiers_are_accepted(self, settings_factory, model: str) -> None:  # type: ignore[no-untyped-def]
        assert settings_factory(ai_model=model).ai.model == model

    def test_the_fast_and_deep_models_are_checked_too(self, settings_factory) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(ValidationError, match="AI_MODEL_FAST"):
            settings_factory(ai_model_fast="bad model")
        with pytest.raises(ValidationError, match="AI_MODEL_DEEP"):
            settings_factory(ai_model_deep="bad model")

    @pytest.mark.parametrize("seconds", [0, -1, 601])
    def test_the_timeout_is_bounded(self, settings_factory, seconds: float) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(ValidationError):
            settings_factory(ai_request_timeout_seconds=seconds)

    @pytest.mark.parametrize("seconds", [0.5, 120, 600])
    def test_a_timeout_inside_the_bounds_is_accepted(
        self, settings_factory, seconds: float
    ) -> None:  # type: ignore[no-untyped-def]
        assert (
            settings_factory(ai_request_timeout_seconds=seconds).ai.request_timeout_seconds
            == seconds
        )


# -- the factory --------------------------------------------------------------------------------
class TestFactory:
    async def test_the_configured_provider_is_built_with_the_configured_model(
        self,
        settings_factory,  # type: ignore[no-untyped-def]
    ) -> None:
        sent: list[httpx.Request] = []

        def answer(request: httpx.Request) -> httpx.Response:
            sent.append(request)
            return httpx.Response(
                200,
                json={"choices": [{"message": {"role": "assistant", "content": "x"}}]},
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        settings = settings_factory(
            nvidia_api_key=KEY, ai_model="vendor/model-a", ai_base_url="https://example.com/v1"
        )
        provider = build_provider(settings, client)
        assert isinstance(provider, NvidiaNimProvider)
        await provider.chat(LLMRequest("vendor/model-a", (ChatMessage("user", "hi"),)))
        assert str(sent[0].url) == "https://example.com/v1/chat/completions"
        assert sent[0].headers["authorization"] == f"Bearer {KEY}"
        assert (await provider.list_capabilities()).model_id == "vendor/model-a"

    async def test_the_configured_timeout_reaches_the_requests(self, settings_factory) -> None:  # type: ignore[no-untyped-def]
        sent: list[httpx.Request] = []

        def answer(request: httpx.Request) -> httpx.Response:
            sent.append(request)
            return httpx.Response(200, json={"data": []})

        client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
        provider = build_provider(
            settings_factory(nvidia_api_key=KEY, ai_request_timeout_seconds=77), client
        )
        stream = provider.stream(LLMRequest("m", (ChatMessage("user", "hi"),)))
        with pytest.raises(ProviderError):
            [chunk async for chunk in stream]
        assert sent[0].extensions["timeout"]["read"] == 77.0

    async def test_a_model_can_be_chosen_per_task(self, settings_factory) -> None:  # type: ignore[no-untyped-def]
        client = httpx.AsyncClient()
        settings = settings_factory(ai_model="a/main", ai_model_deep="a/deep")
        provider = build_provider(settings, client, model=settings.ai.model_deep)
        assert (await provider.list_capabilities()).model_id == "a/deep"

    async def test_without_a_key_the_provider_is_built_and_says_unconfigured(
        self,
        settings_factory,  # type: ignore[no-untyped-def]
    ) -> None:
        def never(request: httpx.Request) -> httpx.Response:  # pragma: no cover
            raise AssertionError("no request may be made without a credential")

        client = httpx.AsyncClient(transport=httpx.MockTransport(never))
        provider = build_provider(settings_factory(), client)
        assert (await provider.health()).status == "UNCONFIGURED"
        with pytest.raises(ProviderError) as exc:
            await provider.chat(LLMRequest("m", (ChatMessage("user", "hi"),)))
        assert exc.value.code == ProviderErrorCode.UNCONFIGURED

    async def test_the_fake_provider_is_built_only_when_asked_for(self, settings_factory) -> None:  # type: ignore[no-untyped-def]
        client = httpx.AsyncClient()
        provider = build_provider(settings_factory(ai_provider="fake"), client)
        assert isinstance(provider, ScriptedProvider)
        assert not isinstance(build_provider(settings_factory(), client), ScriptedProvider)


# -- where the key must never be ----------------------------------------------------------------
def test_the_capabilities_endpoint_never_carries_the_key(settings_factory) -> None:  # type: ignore[no-untyped-def]
    app, _, _, _ = build_auth_app(
        settings_factory,
        session_cookie_name="trading_session_dev",
        session_cookie_secure=False,
        nvidia_api_key=KEY,
    )
    with TestClient(app) as client:
        client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
        response = client.get("/api/v1/meta/capabilities")
        everything = response.text + json.dumps(dict(response.headers))
    assert response.status_code == 200 and KEY not in everything and "nvapi" not in everything


def test_no_browser_code_knows_the_key() -> None:
    """The frontend source never names the key or carries a VITE_ variable for it (M10.3, M10.5)."""

    names = ("NVIDIA_API_KEY", "VITE_NVIDIA", "VITE_AI_KEY", "nvapi-")
    offenders = []
    for path in (REPO_ROOT / "apps" / "web" / "src").rglob("*"):
        if (
            path.suffix in {".ts", ".tsx", ".js", ".jsx", ".json", ".css", ".html"}
            and path.is_file()
        ):
            text = path.read_text(encoding="utf-8", errors="ignore")
            offenders += [f"{path.name}: {n}" for n in names if n in text]
    assert offenders == []


def test_the_example_env_documents_the_key_empty_and_server_only() -> None:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "\nNVIDIA_API_KEY=\n" in text
    assert "VITE_NVIDIA" not in text and "nvapi-" not in text
