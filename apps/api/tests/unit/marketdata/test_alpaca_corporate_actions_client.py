"""The Alpaca corporate-actions client on a mock transport (CLOSEOUT 04-06; ADR-0085).

Nothing here contacts Alpaca: the requests are inspected as the documentation defines them. The
keys are made-up values."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from trading_platform.marketdata.providers.alpaca_corporate_actions import (
    BASE_URL,
    MAX_PAGE_SIZE,
    PATH,
    AlpacaCorporateActionsClient,
)
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

KEY, SECRET = "PKTESTKEYID0001", "test-secret-value-0002-not-real"
START, END = date(2020, 8, 1), date(2020, 9, 30)


def make(handler) -> tuple[AlpacaCorporateActionsClient, list[httpx.Request]]:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = httpx.AsyncClient(base_url=BASE_URL, transport=httpx.MockTransport(record))
    return AlpacaCorporateActionsClient(KEY, SECRET, client=client), seen


def ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=b'{"corporate_actions":{},"next_page_token":null}')


class TestTheRequest:
    async def test_it_asks_the_documented_endpoint_with_the_documented_parameters(self) -> None:
        client, seen = make(ok)
        body = await client.fetch_page(["aapl", " tsla "], START, END)
        assert body == b'{"corporate_actions":{},"next_page_token":null}'
        (request,) = seen
        assert request.method == "GET" and request.url.path == PATH == "/v1/corporate-actions"
        assert str(request.url).startswith("https://data.alpaca.markets/v1/corporate-actions?")
        params = dict(request.url.params)
        assert params == {
            "symbols": "AAPL,TSLA",
            "start": "2020-08-01",
            "end": "2020-09-30",
            "limit": "1000",
            "sort": "asc",
            "region": "us",
            "data_quality": "complete",
        }
        assert MAX_PAGE_SIZE == 1000  # the documented ceiling

    async def test_types_and_the_page_token_are_sent_when_given(self) -> None:
        client, seen = make(ok)
        await client.fetch_page(
            ["AAPL"], START, END, types=["forward_split", "reverse_split"], page_token="tok-2"
        )
        params = dict(seen[0].url.params)
        assert params["types"] == "forward_split,reverse_split" and params["page_token"] == "tok-2"

    async def test_without_them_neither_is_sent(self) -> None:
        client, seen = make(ok)
        await client.fetch_page(["AAPL"], START, END)
        assert "types" not in seen[0].url.params and "page_token" not in seen[0].url.params

    async def test_the_keys_travel_only_in_the_two_documented_headers(self) -> None:
        client, seen = make(ok)
        await client.fetch_page(["AAPL"], START, END)
        request = seen[0]
        assert request.headers["APCA-API-KEY-ID"] == KEY
        assert request.headers["APCA-API-SECRET-KEY"] == SECRET
        assert KEY not in str(request.url) and SECRET not in str(request.url)
        assert KEY not in repr(client) and SECRET not in repr(client)


class TestWhatIsRefusedBeforeAnythingIsSent:
    @pytest.mark.parametrize(
        "symbols", [[], [""], ["  "], ["AA PL"], ["AAPL/../x"], ["AAPL,TSLA"], ["aapl;drop"]]
    )
    async def test_a_bad_symbol_never_reaches_the_wire(self, symbols: list[str]) -> None:
        client, seen = make(ok)
        with pytest.raises(ProviderError) as raised:
            await client.fetch_page(symbols, START, END)
        assert raised.value.category is ProviderErrorCategory.INVALID_REQUEST and seen == []

    async def test_a_reversed_range_never_reaches_the_wire(self) -> None:
        client, seen = make(ok)
        with pytest.raises(ProviderError):
            await client.fetch_page(["AAPL"], END, START)
        assert seen == []

    async def test_a_single_day_range_is_allowed(self) -> None:
        client, seen = make(ok)
        await client.fetch_page(["AAPL"], START, START)
        assert seen[0].url.params["start"] == seen[0].url.params["end"] == "2020-08-01"

    async def test_a_class_share_symbol_is_allowed(self) -> None:
        client, seen = make(ok)
        await client.fetch_page(["BRK.B"], START, END)
        assert seen[0].url.params["symbols"] == "BRK.B"

    def test_both_keys_are_required(self) -> None:
        with pytest.raises(ValueError):
            AlpacaCorporateActionsClient("", SECRET)
        with pytest.raises(ValueError):
            AlpacaCorporateActionsClient(KEY, "  ")


class TestTheAnswer:
    @pytest.mark.parametrize(
        ("status", "category", "retryable"),
        [
            (401, ProviderErrorCategory.AUTH, False),
            (403, ProviderErrorCategory.ENTITLEMENT, False),
            (404, ProviderErrorCategory.NOT_FOUND, False),
            (400, ProviderErrorCategory.INVALID_REQUEST, False),
            (429, ProviderErrorCategory.RATE_LIMIT, True),
            (500, ProviderErrorCategory.TRANSIENT, True),
        ],
    )
    async def test_each_documented_status_maps_to_its_category(
        self, status: int, category: ProviderErrorCategory, retryable: bool
    ) -> None:
        client, _ = make(lambda r: httpx.Response(status, content=b"echo " + SECRET.encode()))
        with pytest.raises(ProviderError) as raised:
            await client.fetch_page(["AAPL"], START, END)
        assert raised.value.category is category and raised.value.retryable is retryable
        assert SECRET not in str(raised.value) and KEY not in str(raised.value)  # no body echo

    async def test_a_rate_limit_carries_the_wait_the_headers_state(self) -> None:
        client, _ = make(lambda r: httpx.Response(429, headers={"retry-after": "7"}))
        with pytest.raises(ProviderError) as raised:
            await client.fetch_page(["AAPL"], START, END)
        assert raised.value.retry_after_seconds == 7

    async def test_a_dropped_connection_is_a_transient_error_without_details(self) -> None:
        def boom(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused for " + SECRET)

        client, _ = make(boom)
        with pytest.raises(ProviderError) as raised:
            await client.fetch_page(["AAPL"], START, END)
        assert raised.value.category is ProviderErrorCategory.TRANSIENT
        assert SECRET not in str(raised.value)

    async def test_a_timeout_is_a_transient_error(self) -> None:
        def slow(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("too slow")

        client, _ = make(slow)
        with pytest.raises(ProviderError) as raised:
            await client.fetch_page(["AAPL"], START, END)
        assert raised.value.category is ProviderErrorCategory.TRANSIENT
        assert "timed out" in raised.value.safe_message
