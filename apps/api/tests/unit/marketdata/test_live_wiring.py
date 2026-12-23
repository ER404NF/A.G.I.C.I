"""Which live streams a process runs, decided from configuration (CLOSEOUT 04-03; ADR-0082).

The keys in these tests are made-up values; the settings come from the shared fixture and the host's
real ``.env`` is never read (``no_alpaca_keys``)."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from trading_platform.marketdata.bus import MarketDataBus
from trading_platform.marketdata.live_wiring import (
    ALPACA_FEED,
    COINBASE_FEED,
    alpaca_definition,
    build_live_runtime,
    coinbase_definition,
    definitions_from_settings,
)
from trading_platform.marketdata.providers.alpaca_ws_transport import AlpacaWsTransport
from trading_platform.marketdata.providers.coinbase_ws_transport import CoinbaseWsTransport

pytestmark = pytest.mark.usefixtures("coinbase_on")

KEY, SECRET = "PKTESTKEYID0001", "test-secret-value-0002-not-real"


def with_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALPACA_API_KEY_ID", KEY)
    monkeypatch.setenv("ALPACA_API_SECRET_KEY", SECRET)


class TestWhichStreamsExist:
    def test_without_keys_only_coinbase_runs_and_alpaca_says_why_not(
        self, settings_factory, no_alpaca_keys: None
    ) -> None:  # type: ignore[no-untyped-def]
        definitions, unconfigured = definitions_from_settings(settings_factory())
        assert [d.provider_id for d in definitions] == ["coinbase_exchange"]
        assert "Alpaca keys are not configured" in unconfigured["alpaca"]
        assert "ALPACA_API_KEY_ID" in unconfigured["alpaca"]
        assert KEY not in repr(unconfigured)

    def test_with_both_keys_alpaca_runs_too(
        self, settings_factory, no_alpaca_keys: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:  # type: ignore[no-untyped-def]
        with_keys(monkeypatch)
        definitions, unconfigured = definitions_from_settings(settings_factory())
        assert [d.provider_id for d in definitions] == ["coinbase_exchange", "alpaca"]
        assert unconfigured == {"tiingo": "TIINGO_API_KEY is not set"}

    def test_the_forex_token_adds_the_forex_stream(
        self, settings_factory, no_alpaca_keys: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:  # type: ignore[no-untyped-def]
        monkeypatch.setenv("TIINGO_API_KEY", SECRET)
        definitions, unconfigured = definitions_from_settings(settings_factory())
        assert [d.provider_id for d in definitions] == ["coinbase_exchange", "tiingo"]
        assert definitions[1].build_bars_from_quotes and "tiingo" not in unconfigured

    def test_one_key_is_not_enough(
        self, settings_factory, no_alpaca_keys: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:  # type: ignore[no-untyped-def]
        monkeypatch.setenv("ALPACA_API_KEY_ID", KEY)
        definitions, unconfigured = definitions_from_settings(settings_factory())
        assert [d.provider_id for d in definitions] == ["coinbase_exchange"]
        assert "ALPACA_API_SECRET_KEY" in unconfigured["alpaca"]


class TestCeilings:
    def test_coinbase_has_no_invented_provider_limit(self) -> None:
        definition = coinbase_definition(28)
        assert definition.app_max == definition.provider_max == 28
        assert definition.feed_id == COINBASE_FEED and definition.build_bars_from_trades is True

    def test_alpaca_uses_the_documented_provider_limit_and_never_exceeds_it(self) -> None:
        assert (
            alpaca_definition(KEY, SECRET, 28).app_max,
            alpaca_definition(KEY, SECRET, 28).provider_max,
        ) == (28, 30)
        capped = alpaca_definition(KEY, SECRET, 500)
        assert capped.app_max == 30 and capped.provider_max == 30
        assert capped.feed_id == ALPACA_FEED and capped.build_bars_from_trades is False

    def test_the_settings_ceiling_reaches_the_definitions(
        self, settings_factory, no_alpaca_keys: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:  # type: ignore[no-untyped-def]
        with_keys(monkeypatch)
        definitions, _ = definitions_from_settings(
            settings_factory(market_data_live_max_symbols=10)
        )
        assert [d.app_max for d in definitions] == [10, 10]


class TestTransportsAndNormalizers:
    def test_each_definition_builds_its_own_real_transport(self) -> None:
        assert isinstance(coinbase_definition(28).transport_factory(), CoinbaseWsTransport)
        transport = alpaca_definition(KEY, SECRET, 28).transport_factory()
        assert isinstance(transport, AlpacaWsTransport)
        assert KEY not in repr(transport) and SECRET not in repr(transport)

    def test_a_custom_alpaca_url_is_used_for_tests_and_the_default_is_the_iex_feed(self) -> None:
        local = alpaca_definition(KEY, SECRET, 28, url="ws://127.0.0.1:1234").transport_factory()
        assert "127.0.0.1:1234" in repr(local)
        default = alpaca_definition(KEY, SECRET, 28).transport_factory()
        assert "wss://stream.data.alpaca.markets/v2/iex" in repr(default)

    def test_each_definition_uses_its_providers_own_normalizer(self) -> None:
        import uuid

        lookup = {"BTC-USD": uuid.UUID(int=1)}.get
        coinbase = coinbase_definition(28).normalizer_factory(lookup, lambda: 1)
        alpaca = alpaca_definition(KEY, SECRET, 28).normalizer_factory(lookup, lambda: 1)
        assert type(coinbase).__name__ == "CoinbaseNormalizer"
        assert type(alpaca).__name__ == "AlpacaNormalizer"


class TestWhatTheEventsCarry:
    """The feed id of a definition is what its normalizer stamps on every event: the sink, the gap
    rows and the browser all rely on the two agreeing, so they are compared with a real message."""

    def test_a_coinbase_trade_carries_the_definitions_feed(self) -> None:
        import uuid

        from tests.fakes.fake_market_ws import match

        definition = coinbase_definition(28)
        normalizer = definition.normalizer_factory(
            {"BTC-USD": uuid.UUID(int=1)}.get, lambda: 1_800_000_000 * 10**9
        )
        trade = normalizer.normalize(match(1), received_at_ns=1_800_000_000 * 10**9).events[0].trade
        assert trade is not None and trade.feed_id == definition.feed_id == "ws"
        assert trade.provider_id == definition.provider_id == "coinbase_exchange"

    def test_an_alpaca_trade_carries_the_definitions_feed(self) -> None:
        import uuid

        from tests.fakes.fake_market_ws import fixture

        definition = alpaca_definition(KEY, SECRET, 28)
        normalizer = definition.normalizer_factory(
            {"AAPL": uuid.UUID(int=1)}.get, lambda: 1_800_000_000 * 10**9
        )
        message = fixture("alpaca", "trade")
        trade = normalizer.normalize(message, received_at_ns=1_800_000_000 * 10**9).events[0].trade
        assert trade is not None and trade.feed_id == definition.feed_id == "iex"
        assert trade.provider_id == definition.provider_id == "alpaca"

    def test_the_key_and_the_secret_go_to_the_right_places(
        self, settings_factory, no_alpaca_keys: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:  # type: ignore[no-untyped-def]
        with_keys(monkeypatch)
        definitions, _ = definitions_from_settings(settings_factory())
        transport = definitions[1].transport_factory()
        assert isinstance(transport, AlpacaWsTransport)
        assert (transport._key, transport._secret) == (KEY, SECRET)


class TestBuildingTheRuntime:
    def test_the_runtime_has_a_stream_per_defined_provider_and_the_settings_timings(
        self, settings_factory, no_alpaca_keys: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:  # type: ignore[no-untyped-def]
        with_keys(monkeypatch)
        engine = create_async_engine("postgresql+psycopg://nobody@127.0.0.1:1/none")  # never opened
        runtime = build_live_runtime(
            settings_factory(market_data_live_idle_close_seconds=12.5),
            engine=engine,
            session_factory=async_sessionmaker(engine),
            bus=MarketDataBus(resolver=_Refuses()),
        )
        assert list(runtime.streams) == ["coinbase_exchange", "alpaca"]
        assert runtime.status()["unconfigured"] == {"tiingo": "TIINGO_API_KEY is not set"}
        assert runtime._timings.idle_close_seconds == 12.5

    def test_the_missing_provider_is_listed_on_the_runtime(
        self, settings_factory, no_alpaca_keys: None
    ) -> None:  # type: ignore[no-untyped-def]
        engine = create_async_engine("postgresql+psycopg://nobody@127.0.0.1:1/none")
        runtime = build_live_runtime(
            settings_factory(),
            engine=engine,
            session_factory=async_sessionmaker(engine),
            bus=MarketDataBus(resolver=_Refuses()),
        )
        assert list(runtime.streams) == ["coinbase_exchange"]
        assert "alpaca" in runtime.status()["unconfigured"]


class TestTheGapScanner:
    """The scanner that queues repairs for the gaps a drop leaves (ADR-0084) comes from settings."""

    def test_the_runtime_gets_a_scanner_and_the_configured_interval(
        self, settings_factory, no_alpaca_keys: None
    ) -> None:  # type: ignore[no-untyped-def]
        engine = create_async_engine("postgresql+psycopg://nobody@127.0.0.1:1/none")
        runtime = build_live_runtime(
            settings_factory(market_data_gap_scan_seconds=7.5),
            engine=engine,
            session_factory=async_sessionmaker(engine),
            bus=MarketDataBus(resolver=_Refuses()),
        )
        assert runtime._timings.gap_scan_seconds == 7.5
        assert runtime._gap_scanner is not None
        assert runtime.status()["gap_repair"] == {"scans": 0, "enqueued": 0, "last_error": None}

    def test_the_default_is_a_minute_and_the_runtime_asks_the_bus_for_demand(
        self, settings_factory, no_alpaca_keys: None
    ) -> None:  # type: ignore[no-untyped-def]
        assert settings_factory().market_data_gap_scan_seconds == 60.0
        engine = create_async_engine("postgresql+psycopg://nobody@127.0.0.1:1/none")
        runtime = build_live_runtime(
            settings_factory(),
            engine=engine,
            session_factory=async_sessionmaker(engine),
            bus=MarketDataBus(resolver=_Refuses()),
        )
        scanner = runtime._gap_scanner
        assert scanner is not None and scanner._has_demand == runtime.has_demand

    @pytest.mark.parametrize("seconds", [0, 0.5, -1])
    def test_a_scan_interval_under_a_second_is_refused(
        self, settings_factory, seconds: float
    ) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(ValueError, match="market_data_gap_scan_seconds"):
            settings_factory(market_data_gap_scan_seconds=seconds)


class _Refuses:
    def resolve(self, instrument_id: object, channel: object) -> object:
        raise AssertionError("not used")
