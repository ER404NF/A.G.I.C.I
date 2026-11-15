"""The Alpaca assets client on a mock transport (CLOSEOUT 03-02; ADR-0088). Nothing contacts Alpaca;
the keys are made-up values."""

from __future__ import annotations

import httpx
import pytest

from trading_platform.marketdata.providers.alpaca_assets import (
    BASE_URL,
    PATH,
    AlpacaAssetsClient,
)
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

KEY, SECRET = "PKTESTKEYID0001", "test-secret-value-0002-not-real"


def make(handler) -> tuple[AlpacaAssetsClient, list[httpx.Request]]:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(record))
    return AlpacaAssetsClient(KEY, SECRET, client=client), seen


def ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=b"[]")


async def test_it_asks_the_documented_endpoint_for_us_equities() -> None:
    client, seen = make(ok)
    assert await client.fetch() == b"[]"
    (request,) = seen
    assert request.method == "GET" and request.url.path == PATH == "/v2/assets"
    assert str(request.url).startswith("https://paper-api.alpaca.markets/v2/assets?")
    assert dict(request.url.params) == {"asset_class": "us_equity"}  # no status: every status


async def test_the_keys_travel_only_in_the_two_documented_headers() -> None:
    client, seen = make(ok)
    await client.fetch()
    request = seen[0]
    assert request.headers["APCA-API-KEY-ID"] == KEY
    assert request.headers["APCA-API-SECRET-KEY"] == SECRET
    assert KEY not in str(request.url) and SECRET not in str(request.url)
    assert KEY not in repr(client) and SECRET not in repr(client)


@pytest.mark.parametrize("asset_class", ["crypto", "us_option", "", "US_EQUITY"])
async def test_a_class_this_build_does_not_map_is_refused_before_a_request(
    asset_class: str,
) -> None:
    client, seen = make(ok)
    with pytest.raises(ProviderError) as raised:
        await client.fetch(asset_class)
    assert raised.value.category is ProviderErrorCategory.INVALID_REQUEST and seen == []


@pytest.mark.parametrize(
    ("status", "category", "retryable"),
    [
        (401, ProviderErrorCategory.AUTH, False),
        (403, ProviderErrorCategory.ENTITLEMENT, False),
        (429, ProviderErrorCategory.RATE_LIMIT, True),
        (500, ProviderErrorCategory.TRANSIENT, True),
        (400, ProviderErrorCategory.INVALID_REQUEST, False),
    ],
)
async def test_each_failure_maps_to_its_category_without_echoing_the_body(
    status: int, category: ProviderErrorCategory, retryable: bool
) -> None:
    client, _ = make(lambda r: httpx.Response(status, content=b"echo " + SECRET.encode()))
    with pytest.raises(ProviderError) as raised:
        await client.fetch()
    assert raised.value.category is category and raised.value.retryable is retryable
    assert SECRET not in str(raised.value) and KEY not in str(raised.value)


async def test_a_dropped_connection_and_a_timeout_are_transient_without_details() -> None:
    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused for " + SECRET)

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    for handler, word in ((refused, "network error"), (slow, "timed out")):
        client, _ = make(handler)
        with pytest.raises(ProviderError) as raised:
            await client.fetch()
        assert raised.value.category is ProviderErrorCategory.TRANSIENT
        assert word in raised.value.safe_message and SECRET not in str(raised.value)


def test_both_keys_are_required() -> None:
    with pytest.raises(ValueError):
        AlpacaAssetsClient("", SECRET)
    with pytest.raises(ValueError):
        AlpacaAssetsClient(KEY, " ")
