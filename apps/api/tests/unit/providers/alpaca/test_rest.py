import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from trading_platform.data_sources.providers.alpaca.rest import AlpacaRestClient, is_range_final
from trading_platform.data_sources.rate_limit import TokenBucketRateLimiter

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "data" / "alpaca"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _paginated_bars_transport() -> httpx.MockTransport:
    page1 = _load("aapl_1m_bars_page1.json")
    page2 = _load("aapl_1m_bars_page2.json")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["APCA-API-KEY-ID"] == "key-id"
        assert request.headers["APCA-API-SECRET-KEY"] == "secret"
        page_token = request.url.params.get("page_token")
        if page_token is None:
            return httpx.Response(200, json=page1)
        assert page_token == "opaque-token-1"
        return httpx.Response(200, json=page2)

    return httpx.MockTransport(handler)


def test_get_bars_single_follows_pagination_until_next_page_token_is_null() -> None:
    fixed_now = datetime(2026, 9, 10, 14, 0, tzinfo=UTC)
    client = AlpacaRestClient(
        "key-id", "secret", transport=_paginated_bars_transport(), now=lambda: fixed_now
    )
    start = datetime(2026, 9, 10, 13, 30, tzinfo=UTC)
    end = datetime(2026, 9, 10, 13, 33, tzinfo=UTC)
    bars = client.get_bars_single("AAPL", "1Min", start, end)
    assert len(bars) == 3
    assert [b.o for b in bars] == [220.10, 220.40, 220.25]


def test_get_bars_single_caches_a_final_range_and_does_not_refetch() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json=_load("aapl_1m_bars_page2.json"))

    end = datetime(2026, 9, 10, 13, 33, tzinfo=UTC)
    now = datetime(2026, 9, 10, 14, 0, tzinfo=UTC)  # end is well past the 15-min restricted window
    assert is_range_final(end, now=now)

    client = AlpacaRestClient(
        "key-id", "secret", transport=httpx.MockTransport(handler), now=lambda: now
    )
    start = datetime(2026, 9, 10, 13, 30, tzinfo=UTC)
    client.get_bars_single("AAPL", "1Min", start, end)
    client.get_bars_single("AAPL", "1Min", start, end)
    assert calls["n"] == 1, "second call for the same final range must be served from cache"


def test_get_bars_single_does_not_cache_a_non_final_range() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json=_load("aapl_1m_bars_page2.json"))

    end = datetime(2026, 9, 10, 13, 59, tzinfo=UTC)
    now = datetime(2026, 9, 10, 14, 0, tzinfo=UTC)  # end is inside the 15-min restricted window
    assert not is_range_final(end, now=now)

    client = AlpacaRestClient(
        "key-id", "secret", transport=httpx.MockTransport(handler), now=lambda: now
    )
    start = datetime(2026, 9, 10, 13, 30, tzinfo=UTC)
    client.get_bars_single("AAPL", "1Min", start, end)
    client.get_bars_single("AAPL", "1Min", start, end)
    assert calls["n"] == 2, "a non-final range must never be served from cache"


def test_get_bars_multi_returns_bars_keyed_by_symbol() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/stocks/bars"
        assert request.url.params["symbols"] == "AAPL,MSFT"
        return httpx.Response(200, json=_load("multi_symbol_bars_page1.json"))

    client = AlpacaRestClient("key-id", "secret", transport=httpx.MockTransport(handler))
    bars = client.get_bars_multi(
        ["AAPL", "MSFT"],
        "1Min",
        datetime(2026, 9, 10, 13, 30, tzinfo=UTC),
        datetime(2026, 9, 10, 13, 31, tzinfo=UTC),
    )
    assert set(bars) == {"AAPL", "MSFT"}
    assert bars["AAPL"][0].o == 220.10
    assert bars["MSFT"][0].o == 410.00


def test_get_latest_quote_parses_the_fixture() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/stocks/AAPL/quotes/latest"
        assert request.url.params["feed"] == "iex"
        return httpx.Response(200, json=_load("aapl_latest_quote.json"))

    client = AlpacaRestClient("key-id", "secret", transport=httpx.MockTransport(handler))
    quote = client.get_latest_quote("AAPL")
    assert quote.ap == 220.42
    assert quote.bp == 220.40


def test_rest_client_waits_when_rate_limited_then_proceeds() -> None:
    sleeps: list[float] = []
    # Frozen clock: the bucket never refills on its own once exhausted.
    limiter = TokenBucketRateLimiter(60, clock=lambda: 0.0)
    limiter.try_acquire(cost=60)  # exhaust the bucket

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_load("aapl_latest_quote.json"))

    client = AlpacaRestClient(
        "key-id",
        "secret",
        transport=httpx.MockTransport(handler),
        rate_limiter=limiter,
        sleep=sleeps.append,
    )
    client.get_latest_quote("AAPL")
    assert sleeps == [1.0]  # 60/min = 1 token/sec; needed 1 more token


def test_rest_client_raises_on_http_error_status() -> None:
    attempts: list[httpx.Request] = []
    waits: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(request)
        return httpx.Response(429, json={"message": "rate limited"})

    client = AlpacaRestClient(
        "key-id", "secret", transport=httpx.MockTransport(handler), sleep=waits.append
    )
    with pytest.raises(httpx.HTTPStatusError):
        client.get_latest_quote("AAPL")
    # M0.46 "Alpaca 429": five attempts on the M0.39 schedule (+ up to 25% jitter), then raise
    assert len(attempts) == 5 and len(waits) == 4
    for waited, base in zip(waits, (1, 2, 4, 8), strict=True):
        assert base <= waited <= base * 1.25


def test_rest_client_retries_a_429_and_then_succeeds() -> None:
    answers = [httpx.Response(429, headers={"Retry-After": "2"}), None]
    waits: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        answer = answers.pop(0)
        return answer or httpx.Response(200, json=_load("aapl_latest_quote.json"))

    client = AlpacaRestClient(
        "key-id", "secret", transport=httpx.MockTransport(handler), sleep=waits.append
    )
    client.get_latest_quote("AAPL")
    assert waits == [2.0]  # Retry-After is honoured
