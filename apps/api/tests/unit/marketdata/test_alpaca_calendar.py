"""Alpaca market calendar client (CLOSEOUT 04-12). No network: httpx's MockTransport answers with
the documented shape (read from "Get US Market Calendar" on 2026-11-05). Nothing here proves the
real service answers this way: that needs the owner's keys (OWNER-ACTIONS 2)."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import UTC, date, datetime

import httpx
import pytest

from trading_platform.data_sources.metrics import DataMetrics
from trading_platform.marketdata.calendar import parse_alpaca_calendar
from trading_platform.marketdata.enums import SessionKind
from trading_platform.marketdata.providers.alpaca_calendar import (
    DOCUMENTED_FIRST_DATE,
    DOCUMENTED_LAST_DATE,
    AlpacaCalendarClient,
)
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

KEY_ID = "PKTESTKEYID0001"  # made-up values for these tests, not credentials
SECRET = "test-secret-value-0002-not-real"

# the example the documentation prints, verbatim
DOCUMENTED_EXAMPLE = [
    {
        "close": "16:00",
        "date": "2025-01-02",
        "open": "09:30",
        "session_close": "2000",
        "session_open": "0400",
        "settlement_date": "2025-01-03",
    }
]


def make(
    handler: Callable[[httpx.Request], httpx.Response], metrics: DataMetrics | None = None
) -> AlpacaCalendarClient:
    client = httpx.AsyncClient(
        base_url="https://paper-api.alpaca.markets", transport=httpx.MockTransport(handler)
    )
    return AlpacaCalendarClient(KEY_ID, SECRET, client=client, metrics=metrics)


def ok(body: object = DOCUMENTED_EXAMPLE) -> httpx.Response:
    return httpx.Response(200, content=json.dumps(body).encode())


class TestRequest:
    async def test_it_asks_the_documented_endpoint_with_inclusive_dates_and_the_key_pair(
        self,
    ) -> None:
        seen: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req)
            return ok()

        await make(handler).fetch(date(2025, 1, 2), date(2025, 1, 10))
        (request,) = seen
        assert request.url.host == "paper-api.alpaca.markets" and request.url.path == "/v2/calendar"
        assert dict(request.url.params) == {"start": "2025-01-02", "end": "2025-01-10"}
        assert request.headers["APCA-API-KEY-ID"] == KEY_ID
        assert request.headers["APCA-API-SECRET-KEY"] == SECRET
        assert KEY_ID not in str(request.url) and SECRET not in str(request.url)

    async def test_the_answer_comes_back_untouched_for_the_parser(self) -> None:
        body = json.dumps(DOCUMENTED_EXAMPLE).encode()
        got = await make(lambda _: httpx.Response(200, content=body)).fetch(
            date(2025, 1, 2), date(2025, 1, 2)
        )
        assert got == body

    async def test_a_single_day_range_is_allowed(self) -> None:
        await make(lambda _: ok()).fetch(date(2025, 1, 2), date(2025, 1, 2))

    @pytest.mark.parametrize(
        ("start", "end"),
        [
            (date(2025, 1, 10), date(2025, 1, 2)),  # reversed
            (date(1969, 12, 31), date(1970, 1, 5)),  # before the documented span
            (date(2029, 12, 1), date(2030, 1, 1)),  # after the documented span
        ],
    )
    async def test_a_range_the_documentation_does_not_cover_is_refused_before_any_request(
        self, start: date, end: date
    ) -> None:
        calls: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            calls.append(req)
            return ok()

        with pytest.raises(ProviderError) as excinfo:
            await make(handler).fetch(start, end)
        assert excinfo.value.category is ProviderErrorCategory.INVALID_REQUEST
        assert not excinfo.value.retryable and calls == []

    async def test_the_documented_first_and_last_dates_themselves_are_allowed(self) -> None:
        # "from 1970 to 2029", spelled out here and not read back from the constants under test
        await make(lambda _: ok([])).fetch(date(1970, 1, 1), date(2029, 12, 31))
        assert (DOCUMENTED_FIRST_DATE, DOCUMENTED_LAST_DATE) == (
            date(1970, 1, 1),
            date(2029, 12, 31),
        )


class TestTheDocumentedExampleThroughTheParser:
    def test_the_printed_row_becomes_three_sessions_in_utc(self) -> None:
        rows = parse_alpaca_calendar(json.dumps(DOCUMENTED_EXAMPLE).encode()).records
        by_kind = {row.session_kind: row for row in rows}
        assert set(by_kind) == {
            SessionKind.PREMARKET,
            SessionKind.REGULAR,
            SessionKind.AFTERMARKET,
        }
        # 2025-01-02, New York on standard time (UTC-5)
        assert by_kind[SessionKind.PREMARKET].open_at == datetime(2025, 1, 2, 9, 0, tzinfo=UTC)
        assert by_kind[SessionKind.REGULAR].open_at == datetime(2025, 1, 2, 14, 30, tzinfo=UTC)
        assert by_kind[SessionKind.REGULAR].close_at == datetime(2025, 1, 2, 21, 0, tzinfo=UTC)
        assert by_kind[SessionKind.AFTERMARKET].close_at == datetime(2025, 1, 3, 1, 0, tzinfo=UTC)

    def test_the_unused_settlement_date_does_not_upset_the_parser(self) -> None:
        result = parse_alpaca_calendar(json.dumps(DOCUMENTED_EXAMPLE).encode())
        assert result.unparsable == 0 and result.total_rows == 1


class TestErrors:
    @staticmethod
    async def failure(response: httpx.Response) -> ProviderError:
        with pytest.raises(ProviderError) as excinfo:
            await make(lambda _: response).fetch(date(2025, 1, 2), date(2025, 1, 3))
        return excinfo.value

    async def test_429_carries_the_wait_the_headers_state(self) -> None:
        error = await self.failure(httpx.Response(429, headers={"retry-after": "9"}))
        assert error.category is ProviderErrorCategory.RATE_LIMIT and error.retryable
        assert error.retry_after_seconds == 9.0
        reset = str(int(time.time()) + 30)
        error = await self.failure(httpx.Response(429, headers={"x-ratelimit-reset": reset}))
        assert error.retry_after_seconds is not None and 0 < error.retry_after_seconds <= 30

    async def test_401_and_403_are_never_retried(self) -> None:
        assert (await self.failure(httpx.Response(401))).category is ProviderErrorCategory.AUTH
        forbidden = await self.failure(httpx.Response(403))
        assert forbidden.category is ProviderErrorCategory.ENTITLEMENT and not forbidden.retryable

    async def test_400_is_an_invalid_request(self) -> None:
        error = await self.failure(httpx.Response(400, json={"message": "bad start"}))
        assert error.category is ProviderErrorCategory.INVALID_REQUEST and not error.retryable

    async def test_500_is_transient(self) -> None:
        error = await self.failure(httpx.Response(500))
        assert error.category is ProviderErrorCategory.TRANSIENT and error.retryable

    @pytest.mark.parametrize("exc", [httpx.ReadTimeout("slow"), httpx.ConnectError("refused")])
    async def test_a_dropped_request_is_transient(self, exc: Exception) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            raise exc

        with pytest.raises(ProviderError) as excinfo:
            await make(handler).fetch(date(2025, 1, 2), date(2025, 1, 3))
        assert excinfo.value.category is ProviderErrorCategory.TRANSIENT

    async def test_no_key_or_secret_ever_appears_in_an_error_or_a_repr(self) -> None:
        provider = make(lambda _: httpx.Response(401, text=f"bad {KEY_ID} {SECRET}"))
        with pytest.raises(ProviderError) as excinfo:
            await provider.fetch(date(2025, 1, 2), date(2025, 1, 3))
        shown = f"{excinfo.value} {excinfo.value.safe_message} {provider!r}"
        assert KEY_ID not in shown and SECRET not in shown

    @pytest.mark.parametrize(("key", "secret"), [("", SECRET), (KEY_ID, "  ")])
    def test_both_keys_are_required(self, key: str, secret: str) -> None:
        with pytest.raises(ValueError):
            AlpacaCalendarClient(key, secret)


class TestMetricsAndLifecycle:
    async def test_a_good_request_is_counted_under_its_own_label(self) -> None:
        metrics = DataMetrics(wall_clock=lambda: 9000.0)
        await make(lambda _: ok(), metrics).fetch(date(2025, 1, 2), date(2025, 1, 3))
        label = {"provider": "alpaca_calendar"}
        assert metrics.get("data_provider_requests_total", status="200", **label) == 1
        assert metrics.get("data_provider_last_success_timestamp", **label) == 9000.0

    @pytest.mark.parametrize(
        ("status", "error_type"), [(429, "rate_limited"), (500, "server_error"), (401, "auth")]
    )
    async def test_an_http_error_is_filed_by_type(self, status: int, error_type: str) -> None:
        metrics = DataMetrics(wall_clock=lambda: 9000.0)
        with pytest.raises(ProviderError):
            await make(lambda _: httpx.Response(status), metrics).fetch(
                date(2025, 1, 2), date(2025, 1, 3)
            )
        label = {"provider": "alpaca_calendar"}
        assert metrics.get("data_provider_errors_total", error_type=error_type, **label) == 1
        assert metrics.get("data_provider_last_success_timestamp", **label) is None

    @pytest.mark.parametrize(
        ("exc", "error_type"),
        [(httpx.ReadTimeout("slow"), "timeout"), (httpx.ConnectError("refused"), "network")],
    )
    async def test_a_dropped_request_is_a_transport_error(
        self, exc: Exception, error_type: str
    ) -> None:
        metrics = DataMetrics(wall_clock=lambda: 9000.0)

        def handler(_: httpx.Request) -> httpx.Response:
            raise exc

        with pytest.raises(ProviderError):
            await make(handler, metrics).fetch(date(2025, 1, 2), date(2025, 1, 3))
        label = {"provider": "alpaca_calendar"}
        assert metrics.get("data_provider_requests_total", status="transport_error", **label) == 1
        assert metrics.get("data_provider_errors_total", error_type=error_type, **label) == 1

    async def test_the_client_it_builds_for_itself_points_at_the_documented_host(self) -> None:
        owner = AlpacaCalendarClient(KEY_ID, SECRET)
        try:
            assert str(owner._client.base_url).rstrip("/") == "https://paper-api.alpaca.markets"
        finally:
            await owner.aclose()

    async def test_aclose_closes_only_a_client_it_created(self) -> None:
        injected = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: ok()))
        await AlpacaCalendarClient(KEY_ID, SECRET, client=injected).aclose()
        assert not injected.is_closed
        await injected.aclose()
        owner = AlpacaCalendarClient(KEY_ID, SECRET)
        await owner.aclose()
        assert owner._client.is_closed
