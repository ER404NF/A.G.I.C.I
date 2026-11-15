"""Alpaca Basic (IEX) REST history adapter (M4.1, M4.9-M4.11, M4.86; CLOSEOUT 04-01).

No network: httpx's MockTransport answers with the documented response shape
(``{"bars": {SYMBOL: [{t, o, h, l, c, v, n, vw}]}, "next_page_token": ...}``, read from Alpaca's own
documentation on 2026-11-05). Nothing here proves the real service answers this way: that needs the
owner's keys (OWNER-ACTIONS 2).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest

from trading_platform.data_sources.metrics import DataMetrics
from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    BarSettlementState,
    MarketDataQuality,
    SessionKind,
)
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.providers.alpaca_rest import (
    CAPABILITIES,
    DAILY_WARNING,
    MAX_PAGES_PER_REQUEST,
    AlpacaMarketDataProvider,
)
from trading_platform.marketdata.providers.contracts import (
    BarFetchRequest,
    LatestRequest,
    MarketDataProvider,
    SubscriptionSet,
)
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

KEY_ID = "PKTESTKEYID0001"  # a made-up value for these tests, not a credential
SECRET = "test-secret-value-0002-not-real"
T0 = 1_767_225_600  # 2026-01-01T00:00:00Z
MIN = 60
NOW_NS = (T0 + 10_000_000) * NS_PER_SECOND  # long after every bar: all settled


def iso(seconds: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


def bar(
    t: int,
    o: str = "100.10",
    h: str = "101.20",
    low: str = "99.90",
    c: str = "100.55",
    v: int = 1200,
    n: int = 14,
    vw: str = "100.42",
) -> dict[str, Any]:
    return {"t": iso(t), "o": o, "h": h, "l": low, "c": c, "v": v, "n": n, "vw": vw}


def page(rows: list[dict[str, Any]], token: str | None = None, symbol: str = "AAPL") -> bytes:
    import json

    return json.dumps({"bars": {symbol: rows}, "next_page_token": token}).encode()


def json_response(body: bytes, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=body, headers={"content-type": "application/json"})


def request(
    start_s: int = T0,
    end_s: int = T0 + 10 * MIN,
    timeframe: int = 60,
    symbol: str = "AAPL",
    **extra: object,
) -> BarFetchRequest:
    return BarFetchRequest(
        instrument_id=uuid.uuid4(),
        provider_symbol=symbol,
        timeframe_seconds=timeframe,
        start_ns=start_s * NS_PER_SECOND,
        end_ns=end_s * NS_PER_SECOND,
        **extra,  # type: ignore[arg-type]
    )


def make(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    clock_ns: int = NOW_NS,
    classifier: Callable[[int], SessionKind] | None = None,
    metrics: DataMetrics | None = None,
) -> AlpacaMarketDataProvider:
    client = httpx.AsyncClient(
        base_url="https://data.alpaca.markets", transport=httpx.MockTransport(handler)
    )
    return AlpacaMarketDataProvider(
        KEY_ID,
        SECRET,
        client=client,
        clock_ns=lambda: clock_ns,
        session_classifier=classifier,
        metrics=metrics,
    )


class TestRequestShape:
    async def test_it_asks_for_the_documented_endpoint_and_always_names_the_iex_feed(self) -> None:
        seen: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req)
            return json_response(page([bar(T0)]))

        await make(handler).fetch_bars(request())
        params = seen[0].url.params
        assert seen[0].url.path == "/v2/stocks/bars"
        assert params["symbols"] == "AAPL"
        assert params["timeframe"] == "1Min"
        assert params["feed"] == "iex"  # the documented default is `sip`, which Basic cannot read
        assert params["adjustment"] == "raw"
        assert params["limit"] == "10000"
        assert params["sort"] == "asc"
        assert params["start"] == "2026-01-01T00:00:00Z"
        assert "page_token" not in params

    async def test_the_documented_inclusive_end_is_sent_one_second_short(self) -> None:
        seen: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req)
            return json_response(page([]))

        await make(handler).fetch_bars(request(end_s=T0 + 10 * MIN))
        assert seen[0].url.params["end"] == "2026-01-01T00:09:59Z"

    @pytest.mark.parametrize(
        ("seconds", "spelling"),
        [
            (60, "1Min"),
            (300, "5Min"),
            (900, "15Min"),
            (1800, "30Min"),
            (3600, "1Hour"),
            (14400, "4Hour"),
            (86400, "1Day"),
        ],
    )
    async def test_every_supported_timeframe_uses_the_documented_spelling(
        self, seconds: int, spelling: str
    ) -> None:
        seen: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req)
            return json_response(page([]))

        await make(handler).fetch_bars(request(end_s=T0 + 30 * 86_400, timeframe=seconds))
        assert seen[0].url.params["timeframe"] == spelling

    @pytest.mark.parametrize(
        ("mode", "spelling"),
        [
            (AdjustmentMode.RAW, "raw"),
            (AdjustmentMode.SPLIT_ADJUSTED, "split"),
            (AdjustmentMode.DIVIDEND_ADJUSTED, "dividend"),
            (AdjustmentMode.SPINOFF_ADJUSTED, "spin-off"),
            (AdjustmentMode.ALL_PROVIDER_ADJUSTED, "all"),
        ],
    )
    async def test_every_adjustment_mode_maps_to_the_documented_value(
        self, mode: AdjustmentMode, spelling: str
    ) -> None:
        seen: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req)
            return json_response(page([]))

        result = await make(handler).fetch_bars(request(adjustment_mode=mode))
        assert seen[0].url.params["adjustment"] == spelling
        assert result.bars == []

    async def test_a_custom_derived_adjustment_is_refused_before_any_request(self) -> None:
        calls: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            calls.append(req)
            return json_response(page([]))

        with pytest.raises(ProviderError) as excinfo:
            await make(handler).fetch_bars(request(adjustment_mode=AdjustmentMode.DERIVED_CUSTOM))
        assert excinfo.value.category is ProviderErrorCategory.INVALID_REQUEST
        assert calls == []

    async def test_an_unsupported_timeframe_is_refused_before_any_request(self) -> None:
        calls: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            calls.append(req)
            return json_response(page([]))

        with pytest.raises(ProviderError) as excinfo:
            await make(handler).fetch_bars(request(timeframe=21_600))  # 6h: not an Alpaca option
        assert excinfo.value.category is ProviderErrorCategory.INVALID_REQUEST
        assert not excinfo.value.retryable and calls == []

    @pytest.mark.parametrize("symbol", ["", "AAPL/../x", "AA PL", "AAPL?x=1", "AAPL,MSFT", "A%41"])
    async def test_a_symbol_that_is_not_a_us_ticker_never_reaches_the_url(
        self, symbol: str
    ) -> None:
        calls: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            calls.append(req)
            return json_response(page([]))

        with pytest.raises(ProviderError) as excinfo:
            await make(handler).fetch_bars(request(symbol=symbol))
        assert excinfo.value.category is ProviderErrorCategory.INVALID_REQUEST
        assert calls == []

    async def test_a_class_share_symbol_is_allowed_and_upper_cased(self) -> None:
        seen: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req)
            return json_response(page([], symbol="BRK.B"))

        await make(handler).fetch_bars(request(symbol="brk.b"))
        assert seen[0].url.params["symbols"] == "BRK.B"


class TestBars:
    async def test_maps_the_documented_fields_to_canonical_bars_without_float_rounding(
        self,
    ) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(
                page([bar(T0 + MIN, "101.10", "102.20", "100.05", "101.90", 900, 7, "101.33")])
            )

        result = await make(handler).fetch_bars(request())
        (only,) = result.bars
        assert only.bar_start_ns == (T0 + MIN) * NS_PER_SECOND
        assert only.bar_end_ns == (T0 + 2 * MIN) * NS_PER_SECOND
        assert (only.open, only.high, only.low, only.close) == (
            Decimal("101.10"),
            Decimal("102.20"),
            Decimal("100.05"),
            Decimal("101.90"),
        )
        assert only.volume == Decimal(900) and only.trade_count == 7
        assert only.vwap == Decimal("101.33")
        assert only.provider_id == "alpaca" and only.feed_id == "iex"
        assert only.quality is MarketDataQuality.FREE_EXCHANGE_LIMITED
        assert only.aggregation_origin is AggregationOrigin.PROVIDER_NATIVE
        assert only.adjustment_mode is AdjustmentMode.RAW
        assert only.settlement_state is BarSettlementState.SETTLED_BY_POLICY
        assert only.revision == 1

    async def test_a_price_with_many_decimals_survives_exactly(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(page([bar(T0, "0.1", "0.30000000000000004", "0.1", "0.2")]))

        (only,) = (await make(handler).fetch_bars(request())).bars
        assert only.high == Decimal(
            "0.30000000000000004"
        )  # a float would print 0.30000000000000004 too
        assert only.open == Decimal("0.1")

    async def test_json_numbers_keep_every_digit_they_were_sent_with(self) -> None:
        # real responses carry JSON numbers, not strings: a float parse would round these
        raw = (
            b'{"bars": {"AAPL": [{"t": "2026-01-01T00:00:00Z", "o": 190.123456789012345678, '
            b'"h": 190.123456789012345679, "l": 190.123456789012345677, '
            b'"c": 190.123456789012345678, "v": 12345678901234567890, "n": 3, '
            b'"vw": 190.123456789012345678}]}, '
            b'"next_page_token": null}'
        )
        (only,) = (await make(lambda _: json_response(raw)).fetch_bars(request())).bars
        assert only.open == Decimal("190.123456789012345678")
        assert only.high == Decimal("190.123456789012345679")
        assert only.low == Decimal("190.123456789012345677")
        assert only.volume == Decimal("12345678901234567890")
        assert only.vwap == Decimal("190.123456789012345678")

    @pytest.mark.parametrize("count", [True, False, "7", 5.5, None])
    async def test_a_trade_count_that_is_not_a_whole_number_is_left_out(self, count: Any) -> None:
        row = bar(T0)
        row["n"] = count
        (only,) = (await make(lambda _: json_response(page([row]))).fetch_bars(request())).bars
        assert only.trade_count is None

    async def test_a_minute_without_trades_is_absent_and_stays_absent(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(page([bar(T0), bar(T0 + 2 * MIN)]))

        result = await make(handler).fetch_bars(request())
        assert [b.bar_start_ns // NS_PER_SECOND for b in result.bars] == [T0, T0 + 2 * MIN]

    async def test_optional_fields_that_are_missing_stay_missing(self) -> None:
        row = bar(T0)
        del row["vw"], row["n"]

        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(page([row]))

        (only,) = (await make(handler).fetch_bars(request())).bars
        assert only.vwap is None and only.trade_count is None

    async def test_an_empty_answer_is_an_empty_result_not_an_error(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(b'{"bars": {}, "next_page_token": null}')

        result = await make(handler).fetch_bars(request())
        assert result.bars == [] and result.request_count == 1 and result.warnings == ()

    async def test_bars_come_back_sorted_and_deduplicated_by_start(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(page([bar(T0 + MIN), bar(T0), bar(T0 + MIN, c="100.99")]))

        result = await make(handler).fetch_bars(request())
        assert [b.bar_start_ns // NS_PER_SECOND for b in result.bars] == [T0, T0 + MIN]
        assert result.bars[1].close == Decimal("100.99")  # the later copy of the same minute wins

    async def test_a_bar_outside_the_requested_range_is_dropped(self) -> None:
        # the provider's `end` is inclusive, ours is exclusive: a bar AT the end must not be kept
        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(page([bar(T0 - MIN), bar(T0), bar(T0 + 10 * MIN)]))

        result = await make(handler).fetch_bars(request(end_s=T0 + 10 * MIN))
        assert [b.bar_start_ns // NS_PER_SECOND for b in result.bars] == [T0]

    async def test_a_bar_that_breaks_ohlc_is_rejected_counted_and_never_repaired(self) -> None:
        broken_high = bar(T0 + MIN, h="99.00")  # high below low
        broken_close = bar(T0 + 2 * MIN, c="500.00")  # close above high

        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(page([bar(T0), broken_high, broken_close]))

        result = await make(handler).fetch_bars(request())
        assert [b.bar_start_ns // NS_PER_SECOND for b in result.bars] == [T0]
        assert any("2 bar(s) broke OHLC invariants" in w for w in result.warnings)

    @pytest.mark.parametrize(
        "row",
        [
            "not an object",
            {"t": "garbage", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1},
            {"t": "2026-01-01T00:00:00+00:00", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1},
            {"t": iso(T0), "o": "abc", "h": 1, "l": 1, "c": 1, "v": 1},
            {"t": iso(T0), "o": 1, "h": 1, "l": 1, "c": 1},  # no volume
            {"t": iso(T0), "o": 1, "h": 1, "l": 1, "c": 1, "v": -5},
        ],
    )
    async def test_a_malformed_row_is_quarantined_not_fatal(self, row: Any) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(page([row, bar(T0 + MIN)]))

        result = await make(handler).fetch_bars(request())
        assert [b.bar_start_ns // NS_PER_SECOND for b in result.bars] == [T0 + MIN]
        assert any("rejected" in w for w in result.warnings)

    async def test_fractional_second_timestamps_keep_their_nanoseconds(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            row = bar(T0)
            row["t"] = "2026-01-01T00:00:00.5Z"
            return json_response(page([row]))

        (only,) = (await make(handler).fetch_bars(request())).bars
        assert only.bar_start_ns == T0 * NS_PER_SECOND + 500_000_000


class TestPaging:
    async def test_pages_are_followed_until_the_token_is_empty(self) -> None:
        seen: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req)
            token = req.url.params.get("page_token")
            if token is None:
                return json_response(page([bar(T0), bar(T0 + MIN)], token="NEXT-1"))
            assert token == "NEXT-1"
            return json_response(page([bar(T0 + 2 * MIN)], token=None))

        result = await make(handler).fetch_bars(request())
        assert result.request_count == len(seen) == 2
        assert [b.bar_start_ns // NS_PER_SECOND for b in result.bars] == [
            T0,
            T0 + MIN,
            T0 + 2 * MIN,
        ]
        assert "page_token" not in seen[0].url.params
        assert seen[1].url.params["start"] == seen[0].url.params["start"]  # same window, next page

    async def test_a_provider_that_never_stops_paging_is_cut_off(self) -> None:
        calls = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return json_response(page([bar(T0)], token=f"T{calls}"))

        with pytest.raises(ProviderError) as excinfo:
            await make(handler).fetch_bars(request())
        assert excinfo.value.category is ProviderErrorCategory.SCHEMA
        assert calls == MAX_PAGES_PER_REQUEST

    async def test_a_token_that_is_not_text_is_a_schema_error_on_the_very_first_page(self) -> None:
        calls = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return json_response(b'{"bars": {"AAPL": []}, "next_page_token": 12345}')

        with pytest.raises(ProviderError) as excinfo:
            await make(handler).fetch_bars(request())
        assert excinfo.value.category is ProviderErrorCategory.SCHEMA
        assert calls == 1  # refused at once, not after paging with a number as the token


class TestSessions:
    @staticmethod
    def classifier(ns: int) -> SessionKind:
        return SessionKind.PREMARKET if ns < (T0 + 5 * MIN) * NS_PER_SECOND else SessionKind.REGULAR

    async def test_intraday_bars_carry_the_session_the_calendar_assigns(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(page([bar(T0), bar(T0 + 6 * MIN)]))

        result = await make(handler, classifier=self.classifier).fetch_bars(request())
        assert [b.session_kind for b in result.bars] == [SessionKind.PREMARKET, SessionKind.REGULAR]
        assert result.warnings == ()

    async def test_without_a_calendar_intraday_bars_are_unknown_and_the_result_says_so(
        self,
    ) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(page([bar(T0), bar(T0 + MIN)]))

        result = await make(handler).fetch_bars(request())
        assert {b.session_kind for b in result.bars} == {SessionKind.UNKNOWN}
        assert any("2 bar(s) have an UNKNOWN session" in w for w in result.warnings)

    async def test_daily_bars_are_regular_with_the_assumption_written_next_to_them(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(page([bar(T0, v=5_000_000)]))

        result = await make(handler, classifier=self.classifier).fetch_bars(
            request(end_s=T0 + 5 * 86_400, timeframe=86_400)
        )
        assert [b.session_kind for b in result.bars] == [SessionKind.REGULAR]
        assert DAILY_WARNING in result.warnings


class TestRestrictedWindow:
    async def test_a_range_reaching_into_the_last_15_minutes_carries_a_warning(self) -> None:
        now = (T0 + 20 * MIN) * NS_PER_SECOND

        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(page([bar(T0)]))

        result = await make(handler, clock_ns=now).fetch_bars(request(end_s=T0 + 10 * MIN))
        assert any("15 minutes" in w for w in result.warnings)

    async def test_an_older_range_carries_no_such_warning(self) -> None:
        now = (T0 + 40 * MIN) * NS_PER_SECOND

        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(page([bar(T0)]))

        result = await make(handler, clock_ns=now).fetch_bars(request(end_s=T0 + 10 * MIN))
        assert not any("15 minutes" in w for w in result.warnings)

    async def test_a_bar_that_just_closed_is_provisional_not_settled(self) -> None:
        now = (T0 + MIN + 10) * NS_PER_SECOND  # ten seconds after the bar closed (< 90 s policy)

        def handler(_: httpx.Request) -> httpx.Response:
            return json_response(page([bar(T0)]))

        (only,) = (await make(handler, clock_ns=now).fetch_bars(request())).bars
        assert only.settlement_state is BarSettlementState.PROVISIONAL


class TestErrors:
    @staticmethod
    async def failure(response: httpx.Response) -> ProviderError:
        with pytest.raises(ProviderError) as excinfo:
            await make(lambda _: response).fetch_bars(request())
        return excinfo.value

    async def test_429_with_retry_after_is_a_retryable_rate_limit_that_names_the_wait(self) -> None:
        error = await self.failure(httpx.Response(429, headers={"retry-after": "7"}))
        assert error.category is ProviderErrorCategory.RATE_LIMIT and error.retryable
        assert error.retry_after_seconds == 7.0 and error.http_status == 429

    async def test_429_with_only_the_documented_reset_header_derives_the_wait(self) -> None:
        reset = str(int(time.time()) + 30)
        error = await self.failure(httpx.Response(429, headers={"x-ratelimit-reset": reset}))
        assert error.category is ProviderErrorCategory.RATE_LIMIT
        assert error.retry_after_seconds is not None and 0 < error.retry_after_seconds <= 30

    async def test_401_is_an_auth_error_that_is_never_retried(self) -> None:
        error = await self.failure(httpx.Response(401, json={"message": "forbidden."}))
        assert error.category is ProviderErrorCategory.AUTH and not error.retryable

    async def test_403_is_an_entitlement_error_that_is_never_retried(self) -> None:
        error = await self.failure(httpx.Response(403))
        assert error.category is ProviderErrorCategory.ENTITLEMENT and not error.retryable

    async def test_404_is_not_found(self) -> None:
        assert (await self.failure(httpx.Response(404))).category is ProviderErrorCategory.NOT_FOUND

    async def test_400_is_an_invalid_request_that_is_never_retried(self) -> None:
        error = await self.failure(httpx.Response(400, json={"message": "invalid timeframe"}))
        assert error.category is ProviderErrorCategory.INVALID_REQUEST and not error.retryable

    @pytest.mark.parametrize("status", [500, 502, 503])
    async def test_a_server_error_is_transient_and_retryable(self, status: int) -> None:
        error = await self.failure(httpx.Response(status))
        assert error.category is ProviderErrorCategory.TRANSIENT and error.retryable

    @pytest.mark.parametrize(
        ("exc", "category"),
        [
            (httpx.ReadTimeout("slow"), ProviderErrorCategory.TRANSIENT),
            (httpx.ConnectError("refused"), ProviderErrorCategory.TRANSIENT),
        ],
    )
    async def test_a_dropped_request_is_transient(
        self, exc: Exception, category: ProviderErrorCategory
    ) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            raise exc

        with pytest.raises(ProviderError) as excinfo:
            await make(handler).fetch_bars(request())
        assert excinfo.value.category is category and excinfo.value.retryable

    async def test_a_body_that_is_not_json_is_a_parse_error(self) -> None:
        error = await self.failure(httpx.Response(200, content=b"<html>maintenance</html>"))
        assert error.category is ProviderErrorCategory.PARSE

    @pytest.mark.parametrize(
        "body",
        [
            b"[]",
            b'{"bars": []}',
            b'{"nope": 1}',
            b'{"bars": {"AAPL": null}}',
            b'{"bars": {"AAPL": 3}}',
        ],
    )
    async def test_an_unexpected_shape_is_a_schema_error(self, body: bytes) -> None:
        error = await self.failure(json_response(body))
        assert error.category is ProviderErrorCategory.SCHEMA

    async def test_no_key_or_secret_ever_appears_in_an_error_a_repr_or_a_url(self) -> None:
        seen: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req)
            return httpx.Response(401, text=f"bad keys {KEY_ID} {SECRET}")

        provider = make(handler)
        with pytest.raises(ProviderError) as excinfo:
            await provider.fetch_bars(request())
        shown = f"{excinfo.value} {excinfo.value.safe_message} {provider!r}"
        assert KEY_ID not in shown and SECRET not in shown
        assert KEY_ID not in str(seen[0].url) and SECRET not in str(seen[0].url)
        assert seen[0].headers["APCA-API-KEY-ID"] == KEY_ID  # the documented header pair
        assert seen[0].headers["APCA-API-SECRET-KEY"] == SECRET

    def test_both_keys_are_required(self) -> None:
        with pytest.raises(ValueError):
            AlpacaMarketDataProvider("", SECRET)
        with pytest.raises(ValueError):
            AlpacaMarketDataProvider(KEY_ID, "   ")


class TestMetrics:
    """M0.47: each request is counted by status, never by URL or symbol."""

    @staticmethod
    def build(handler: Callable[[httpx.Request], httpx.Response]):
        metrics = DataMetrics(wall_clock=lambda: 9000.0)
        return make(handler, metrics=metrics), metrics

    async def test_a_good_request_is_counted_and_marks_the_last_success(self) -> None:
        provider, metrics = self.build(lambda _: json_response(page([bar(T0)])))
        await provider.fetch_bars(request())
        label = {"provider": "alpaca"}
        assert metrics.get("data_provider_requests_total", status="200", **label) == 1
        assert metrics.get("data_provider_last_success_timestamp", **label) == 9000.0

    @pytest.mark.parametrize(
        ("status", "error_type"),
        [
            (429, "rate_limited"),
            (500, "server_error"),
            (401, "auth"),
            (403, "auth"),
            (404, "client_error"),
        ],
    )
    async def test_an_http_error_is_filed_by_type(self, status: int, error_type: str) -> None:
        provider, metrics = self.build(lambda _: httpx.Response(status))
        with pytest.raises(ProviderError):
            await provider.fetch_bars(request())
        label = {"provider": "alpaca"}
        assert metrics.get("data_provider_requests_total", status=str(status), **label) == 1
        assert metrics.get("data_provider_errors_total", error_type=error_type, **label) == 1
        assert metrics.get("data_provider_last_success_timestamp", **label) is None

    async def test_a_timeout_is_a_transport_error(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        provider, metrics = self.build(handler)
        with pytest.raises(ProviderError):
            await provider.fetch_bars(request())
        label = {"provider": "alpaca"}
        assert metrics.get("data_provider_requests_total", status="transport_error", **label) == 1
        assert metrics.get("data_provider_errors_total", error_type="timeout", **label) == 1

    async def test_the_symbol_and_the_keys_are_not_labels(self) -> None:
        provider, metrics = self.build(lambda _: json_response(page([bar(T0)])))
        await provider.fetch_bars(request())
        text = metrics.render_prometheus()
        assert "AAPL" not in text and KEY_ID not in text and SECRET not in text


class TestCapabilitiesAndHealth:
    def test_it_says_what_it_can_and_cannot_do(self) -> None:
        assert CAPABILITIES.max_live_symbols == 30  # Basic plan: 30 WebSocket symbols
        assert CAPABILITIES.historical_bar_timeframes == {60, 300, 900, 1800, 3600, 14400, 86400}
        assert CAPABILITIES.realtime_channels == {"trades", "quotes", "bars"}
        assert not CAPABILITIES.latest_snapshot and not CAPABILITIES.corporate_actions
        assert CAPABILITIES.quality is MarketDataQuality.FREE_EXCHANGE_LIMITED

    def test_it_satisfies_the_provider_protocol(self) -> None:
        assert isinstance(make(lambda _: json_response(page([]))), MarketDataProvider)

    async def test_latest_and_stream_are_refused_not_faked(self) -> None:
        provider = make(lambda _: json_response(page([])))
        with pytest.raises(ProviderError):
            await provider.fetch_latest(LatestRequest(uuid.uuid4(), "AAPL"))
        with pytest.raises(ProviderError):
            async for _ in provider.stream(SubscriptionSet(frozenset({"AAPL"}))):
                pass

    async def test_health_asks_the_documented_latest_bars_endpoint(self) -> None:
        seen: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req)
            return json_response(b'{"bars": {"AAPL": {}}}')

        health = await make(handler).health()
        assert health.ok and seen[0].url.path == "/v2/stocks/bars/latest"
        assert seen[0].url.params["feed"] == "iex"

    @pytest.mark.parametrize("status", [401, 403, 500])
    async def test_health_is_not_ok_when_the_keys_or_the_plan_are_wrong(self, status: int) -> None:
        health = await make(lambda _: httpx.Response(status)).health()
        assert not health.ok and str(status) in health.detail

    async def test_health_is_not_ok_when_unreachable(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        health = await make(handler).health()
        assert not health.ok and "unreachable" in health.detail
        assert KEY_ID not in health.detail and SECRET not in health.detail

    async def test_aclose_closes_only_a_client_it_created(self) -> None:
        injected = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200)))
        await AlpacaMarketDataProvider(KEY_ID, SECRET, client=injected).aclose()
        assert not injected.is_closed  # the caller owns it
        await injected.aclose()
        owner = AlpacaMarketDataProvider(KEY_ID, SECRET)
        await owner.aclose()
        assert owner._client.is_closed
