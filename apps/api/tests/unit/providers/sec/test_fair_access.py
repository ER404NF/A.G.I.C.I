import httpx
import pytest

from trading_platform.data_sources.providers.sec.fair_access import (
    SEC_SAFE_REQUESTS_PER_SECOND,
    SecHttpClient,
    build_sec_rate_limiter,
    build_user_agent,
)


def test_build_user_agent_matches_secs_documented_format() -> None:
    assert build_user_agent("TradingResearchPlatform", "contact@example.com") == (
        "TradingResearchPlatform contact@example.com"
    )


@pytest.mark.parametrize(
    "app_name,email",
    [("", "a@b.com"), ("App", ""), ("App", "not-an-email")],
)
def test_build_user_agent_rejects_missing_or_invalid_fields(app_name: str, email: str) -> None:
    with pytest.raises(ValueError):
        build_user_agent(app_name, email)


def test_sec_safe_rate_stays_below_the_published_10_per_second_limit() -> None:
    assert 0 < SEC_SAFE_REQUESTS_PER_SECOND < 10


def test_build_sec_rate_limiter_allows_a_burst_of_8() -> None:
    limiter = build_sec_rate_limiter(clock=lambda: 0.0)
    for _ in range(8):
        assert limiter.try_acquire() is True
    assert limiter.try_acquire() is False


def test_sec_http_client_sends_required_user_agent_header() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["user_agent"] = request.headers["User-Agent"]
        return httpx.Response(200, json={"ok": True})

    with SecHttpClient(
        app_name="TradingResearchPlatform",
        contact_email="contact@example.com",
        transport=httpx.MockTransport(handler),
    ) as client:
        result = client.get_json("https://data.sec.gov/anything")

    assert seen["user_agent"] == "TradingResearchPlatform contact@example.com"
    assert result == {"ok": True}
