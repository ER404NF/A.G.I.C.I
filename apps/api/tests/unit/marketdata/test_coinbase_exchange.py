"""Coinbase Exchange public candles adapter (M4.19-M4.23, M4.86, M4.139). No network: httpx mock."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import httpx
import pytest

from trading_platform.marketdata.enums import (
    AdjustmentMode,
    AggregationOrigin,
    BarSettlementState,
    SessionKind,
)
from trading_platform.marketdata.models import NS_PER_SECOND
from trading_platform.marketdata.providers import registry
from trading_platform.marketdata.providers.coinbase_exchange import (
    CAPABILITIES,
    MAX_CANDLES,
    CoinbaseExchangeProvider,
)
from trading_platform.marketdata.providers.contracts import BarFetchRequest, SubscriptionSet
from trading_platform.marketdata.providers.errors import ProviderError, ProviderErrorCategory

T0 = 1_767_225_600  # 2026-01-01T00:00:00Z
MIN = 60
NOW_NS = (T0 + 10_000_000) * NS_PER_SECOND  # long after every bar: all settled


def request(
    start_s: int = T0,
    end_s: int = T0 + 10 * MIN,
    timeframe: int = 60,
    symbol: str = "BTC-USD",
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


def candle(t: int, o: float = 100, h: float = 101, low: float = 99, c: float = 100.5, v: float = 2):
    return [t, low, h, o, c, v]  # Coinbase order: time, low, high, open, close, volume


def provider(handler: Callable[[httpx.Request], httpx.Response]) -> CoinbaseExchangeProvider:
    client = httpx.AsyncClient(
        base_url="https://api.exchange.coinbase.com", transport=httpx.MockTransport(handler)
    )
    return CoinbaseExchangeProvider(client=client, clock_ns=lambda: NOW_NS)


class TestCandles:
    async def test_maps_the_provider_column_order_to_canonical_bars(self) -> None:
        seen: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req)
            return httpx.Response(
                200,
                json=[
                    candle(T0 + MIN, 101, 103, 100, 102.5, 3.25),
                    candle(T0, 100, 102, 99, 101, 1),
                ],
            )

        result = await provider(handler).fetch_bars(request())
        assert [b.bar_start_ns for b in result.bars] == [
            T0 * NS_PER_SECOND,
            (T0 + MIN) * NS_PER_SECOND,
        ]
        second = result.bars[1]
        assert (second.open, second.high, second.low, second.close) == (
            second.open.__class__("101"),
            second.open.__class__("103"),
            second.open.__class__("100"),
            second.open.__class__("102.5"),
        )
        assert str(second.volume) == "3.25"
        assert second.bar_end_ns - second.bar_start_ns == 60 * NS_PER_SECOND
        assert second.provider_id == "coinbase_exchange" and second.feed_id == "public_rest"
        assert second.session_kind is SessionKind.CONTINUOUS_24_7
        assert second.aggregation_origin is AggregationOrigin.PROVIDER_NATIVE
        assert second.adjustment_mode is AdjustmentMode.RAW
        assert second.settlement_state is BarSettlementState.SETTLED_BY_POLICY
        assert second.vwap is None and second.trade_count is None  # nothing invented
        assert result.warnings == () and result.request_count == 1
        assert seen[0].url.path == "/products/BTC-USD/candles"
        assert seen[0].url.params["granularity"] == "60"
        assert seen[0].url.params["start"] == "2026-01-01T00:00:00Z"
        assert (
            seen[0].url.params["end"] == "2026-01-01T00:09:59Z"
        )  # exclusive end, one second short

    async def test_a_bucket_with_no_trades_is_absent_not_a_fake_zero_candle(self) -> None:
        # M4.139: candles at 10:00 and 10:02 must not produce a synthetic 10:01
        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=[candle(T0 + 2 * MIN), candle(T0)])

        result = await provider(handler).fetch_bars(request())
        assert [b.bar_start_ns // NS_PER_SECOND for b in result.bars] == [T0, T0 + 2 * MIN]

    async def test_a_long_range_is_split_into_windows_of_at_most_300_candles(self) -> None:
        calls: list[tuple[str, str]] = []

        def handler(req: httpx.Request) -> httpx.Response:
            calls.append((req.url.params["start"], req.url.params["end"]))
            return httpx.Response(200, json=[])

        span = 700 * MIN
        result = await provider(handler).fetch_bars(request(end_s=T0 + span))
        assert result.request_count == len(calls) == 3
        assert MAX_CANDLES == 300
        assert calls[0][0] == "2026-01-01T00:00:00Z"
        assert calls[1][0] == "2026-01-01T05:00:00Z"  # the next window starts where the last ended

    async def test_a_boundary_bucket_repeated_by_the_provider_is_one_bar(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=[candle(T0 + 300 * MIN), candle(T0 + 299 * MIN)])

        result = await provider(handler).fetch_bars(request(end_s=T0 + 600 * MIN))
        starts = [b.bar_start_ns // NS_PER_SECOND for b in result.bars]
        assert starts == sorted(set(starts))
        assert starts.count(T0 + 300 * MIN) == 1

    async def test_candles_outside_the_requested_range_are_dropped(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=[candle(T0 - MIN), candle(T0 + 20 * MIN), candle(T0)])

        result = await provider(handler).fetch_bars(request())
        assert [b.bar_start_ns // NS_PER_SECOND for b in result.bars] == [T0]

    async def test_a_candle_that_breaks_ohlc_is_rejected_and_counted_never_clamped(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json=[candle(T0, h=98), candle(T0 + MIN), [T0 + 2 * MIN, "x", 1, 1, 1, 1]]
            )

        result = await provider(handler).fetch_bars(request())
        assert [b.bar_start_ns // NS_PER_SECOND for b in result.bars] == [T0 + MIN]
        assert "2 candle(s) broke OHLC invariants" in result.warnings[0]

    async def test_a_recent_bar_is_provisional_not_final(self) -> None:
        client = httpx.AsyncClient(
            base_url="https://x",
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[candle(T0)])),
        )
        live = CoinbaseExchangeProvider(
            client=client, clock_ns=lambda: (T0 + MIN + 5) * NS_PER_SECOND
        )
        (bar,) = (await live.fetch_bars(request())).bars
        assert bar.settlement_state is BarSettlementState.PROVISIONAL

    async def test_exact_digits_are_kept(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                content=(
                    b"[[%d, 0.10000001, 0.30000001, 0.20000001, 0.25000001, 12.500000010000001]]"
                    % T0
                ),
                headers={"content-type": "application/json"},
            )

        (bar,) = (await provider(handler).fetch_bars(request())).bars
        assert str(bar.open) == "0.20000001" and str(bar.volume) == "12.500000010000001"
        assert str(bar.close) == "0.25000001"


class TestErrors:
    @pytest.mark.parametrize(
        ("status", "category", "retryable"),
        [
            (429, ProviderErrorCategory.RATE_LIMIT, True),
            (404, ProviderErrorCategory.NOT_FOUND, False),
            (400, ProviderErrorCategory.INVALID_REQUEST, False),
            (403, ProviderErrorCategory.AUTH, False),
            (503, ProviderErrorCategory.TRANSIENT, True),
        ],
    )
    async def test_http_failures_are_classified(
        self, status: int, category: ProviderErrorCategory, retryable: bool
    ) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(status, headers={"retry-after": "3"}, text="nope")

        with pytest.raises(ProviderError) as caught:
            await provider(handler).fetch_bars(request())
        assert caught.value.category is category and caught.value.http_status == status
        if category is ProviderErrorCategory.RATE_LIMIT:
            assert caught.value.retry_after_seconds == 3.0
        assert (
            caught.value.category
            in {ProviderErrorCategory.RATE_LIMIT, ProviderErrorCategory.TRANSIENT}
        ) is retryable

    async def test_network_and_timeout_failures_are_transient(self) -> None:
        def boom(_: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("slow")

        def refused(_: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        for handler in (boom, refused):
            with pytest.raises(ProviderError) as caught:
                await provider(handler).fetch_bars(request())
            assert caught.value.category is ProviderErrorCategory.TRANSIENT

    async def test_garbage_is_a_parse_or_schema_error(self) -> None:
        for response, category in (
            (httpx.Response(200, text="<html>"), ProviderErrorCategory.PARSE),
            (httpx.Response(200, json={"message": "hi"}), ProviderErrorCategory.SCHEMA),
            (httpx.Response(200, json=[[1, 2]]), ProviderErrorCategory.SCHEMA),
        ):
            with pytest.raises(ProviderError) as caught:
                await provider(lambda _, r=response: r).fetch_bars(request())  # type: ignore[misc]
            assert caught.value.category is category

    async def test_unsupported_requests_are_refused_before_any_network_call(self) -> None:
        def never(_: httpx.Request) -> httpx.Response:
            raise AssertionError("no request should be made")

        p = provider(never)
        for bad in (
            request(timeframe=120),  # not a Coinbase granularity
            request(symbol="btc/usd"),
            request(symbol="../etc"),
            request(symbol=""),
            request(adjustment_mode=AdjustmentMode.SPLIT_ADJUSTED),
            request(start_s=T0 + 10, end_s=T0),
        ):
            with pytest.raises(ProviderError) as caught:
                await p.fetch_bars(bad)
            assert caught.value.category is ProviderErrorCategory.INVALID_REQUEST

    async def test_lowercase_products_are_normalised(self) -> None:
        seen: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req.url.path)
            return httpx.Response(200, json=[])

        await provider(handler).fetch_bars(request(symbol="eth-usd"))
        assert seen == ["/products/ETH-USD/candles"]


@pytest.mark.usefixtures("coinbase_on")
class TestCapabilitiesAndRegistry:
    def test_it_says_what_it_cannot_do(self) -> None:
        assert CAPABILITIES.realtime_channels == frozenset()
        assert not CAPABILITIES.latest_snapshot and not CAPABILITIES.trades
        assert CAPABILITIES.historical_bar_timeframes == {60, 300, 900, 3600, 21600, 86400}

    async def test_latest_and_stream_are_refused_not_faked(self) -> None:
        p = provider(lambda _: httpx.Response(200, json=[]))
        with pytest.raises(ProviderError):
            await p.fetch_latest(None)  # type: ignore[arg-type]
        with pytest.raises(ProviderError):
            async for _ in p.stream(SubscriptionSet(frozenset({"BTC-USD"}))):
                pass

    async def test_health_reports_reachability(self) -> None:
        ok = await provider(lambda _: httpx.Response(200, json={})).health()
        down = await provider(lambda _: httpx.Response(500)).health()
        assert ok.ok and not down.ok

    def test_it_is_a_built_in_adapter_without_changing_the_test_registry(self) -> None:
        # Alpaca is built in too since 04-01 but needs the owner's keys; whether it can be built is
        # host-dependent, so that is pinned in providers/test_registry.py with a hermetic .env
        assert registry.has_adapter("coinbase_exchange")
        assert isinstance(registry.build_adapter("coinbase_exchange"), CoinbaseExchangeProvider)
        assert not registry.ADAPTER_FACTORIES  # fakes still start from empty
        assert "coinbase_exchange" in registry.registered_ids()

    def test_no_credentials_are_ever_sent(self) -> None:
        client = CoinbaseExchangeProvider()._client
        assert "authorization" not in {k.lower() for k in client.headers}
        assert not any("key" in k.lower() for k in client.headers)


class TestMetrics:
    """M0.47: each request the adapter makes is counted, by status, never by URL."""

    @staticmethod
    def build(handler: Callable[[httpx.Request], httpx.Response]):
        from trading_platform.data_sources.metrics import DataMetrics

        metrics = DataMetrics(wall_clock=lambda: 9000.0)
        client = httpx.AsyncClient(
            base_url="https://api.exchange.coinbase.com", transport=httpx.MockTransport(handler)
        )
        return CoinbaseExchangeProvider(
            client=client, clock_ns=lambda: NOW_NS, metrics=metrics
        ), metrics

    async def test_a_good_request_is_counted_and_marks_the_last_success(self) -> None:
        prov, metrics = self.build(lambda req: httpx.Response(200, json=[candle(T0)]))
        await prov.fetch_bars(request(end_s=T0 + MIN))
        label = {"provider": "coinbase_exchange"}
        assert metrics.get("data_provider_requests_total", status="200", **label) == 1
        assert metrics.get("data_provider_latency_ms", **label) is not None
        assert metrics.get("data_provider_last_success_timestamp", **label) == 9000.0

    @pytest.mark.parametrize(
        ("status", "error_type"),
        [(429, "rate_limited"), (500, "server_error"), (404, "client_error")],
    )
    async def test_an_http_error_is_filed_by_type(self, status: int, error_type: str) -> None:
        prov, metrics = self.build(lambda req: httpx.Response(status))
        with pytest.raises(ProviderError):
            await prov.fetch_bars(request())
        label = {"provider": "coinbase_exchange"}
        assert metrics.get("data_provider_requests_total", status=str(status), **label) == 1
        assert metrics.get("data_provider_errors_total", error_type=error_type, **label) == 1
        assert metrics.get("data_provider_last_success_timestamp", **label) is None

    @pytest.mark.parametrize(
        ("exc", "error_type"),
        [(httpx.ReadTimeout("slow"), "timeout"), (httpx.ConnectError("refused"), "network")],
    )
    async def test_a_dropped_request_is_a_transport_error(
        self, exc: Exception, error_type: str
    ) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            raise exc

        prov, metrics = self.build(handler)
        with pytest.raises(ProviderError):
            await prov.fetch_bars(request())
        label = {"provider": "coinbase_exchange"}
        assert metrics.get("data_provider_requests_total", status="transport_error", **label) == 1
        assert metrics.get("data_provider_errors_total", error_type=error_type, **label) == 1

    async def test_the_product_is_not_a_label(self) -> None:
        prov, metrics = self.build(lambda req: httpx.Response(200, json=[candle(T0)]))
        await prov.fetch_bars(request(end_s=T0 + MIN))
        assert "BTC-USD" not in metrics.render_prometheus()
