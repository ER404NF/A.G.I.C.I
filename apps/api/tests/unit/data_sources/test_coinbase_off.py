"""Coinbase's terms do not cover an app given to other people: the installed app can never reach it,
and a checkout run from source does only when its one setting is on."""

from __future__ import annotations

import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from trading_platform.core.config import (
    get_settings,
    provider_credentials_present,
    read_provider_credentials,
    sec_user_agent,
)
from trading_platform.data_sources.coinbase_gate import (
    CoinbaseOffError,
    refuse_coinbase,
    refuse_in_installed_app,
)
from trading_platform.data_sources.directory_fetch import FetchError, HttpDirectoryFetcher
from trading_platform.data_sources.providers.coinbase.rest import CoinbaseRestClient
from trading_platform.instruments.cli import _alpaca_assets_source
from trading_platform.instruments.config import load_instrument_master_config
from trading_platform.instruments.enums import InstrumentType
from trading_platform.marketdata.live_wiring import definitions_from_settings
from trading_platform.marketdata.providers import registry
from trading_platform.marketdata.providers.coinbase_exchange import CoinbaseExchangeProvider
from trading_platform.marketdata.providers.coinbase_ws_transport import CoinbaseWsTransport
from trading_platform.marketdata.providers.policy import DeploymentMode, MarketDataPurpose
from trading_platform.marketdata.providers.resolver import (
    NO_CRYPTO,
    NO_STOCKS,
    DataKind,
    InstrumentContext,
    MarketDataResolver,
    ResolverConfig,
)
from trading_platform.marketdata.service_wiring import source_policy
from trading_platform.meta.instrument_refresh import NothingLoaded, refresh_instrument_list

SRC = Path(__file__).resolve().parents[3] / "src"
PRODUCTS = "https://api.exchange.coinbase.com/products"


@pytest.fixture
def lookups(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Every host name the process tries to find. None is ever found."""

    asked: list[str] = []

    def getaddrinfo(host: Any, *_: Any, **__: Any) -> Any:
        asked.append(str(host))
        raise socket.gaierror("no network in this test")

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    get_settings.cache_clear()
    yield asked
    get_settings.cache_clear()


@pytest.fixture
def desktop(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, lookups: list[str]) -> list[str]:
    """The installed app, with someone trying to turn Coinbase and Alpaca on."""

    (tmp_path / "index.html").write_text("x", encoding="utf-8")
    for name, value in {
        "DESKTOP_MODE": "true",
        "DESKTOP_WEB_ROOT": str(tmp_path),
        "APP_HOST": "127.0.0.1",
        "APP_PORT": "8010",
        "APP_FRONTEND_ORIGIN": "http://127.0.0.1:8010",
        "MARKET_DATA_COINBASE_ENABLED": "true",
        "ALPACA_API_KEY_ID": "test-id",
        "ALPACA_API_SECRET_KEY": "test-secret",
        "FRED_API_KEY": "test-fred",
    }.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    assert get_settings().desktop_mode
    return lookups


async def _try_everything() -> None:
    assert not registry.has_adapter("coinbase_exchange")
    assert registry.build_adapter("coinbase_exchange") is None
    with pytest.raises(CoinbaseOffError):
        CoinbaseExchangeProvider()
    with pytest.raises(CoinbaseOffError):
        CoinbaseRestClient()
    with pytest.raises(CoinbaseOffError):
        await CoinbaseWsTransport().connect()
    async with HttpDirectoryFetcher(
        allowed_hosts={"api.exchange.coinbase.com"}, user_agent="test"
    ) as fetcher:
        with pytest.raises(FetchError, match="switched off"):
            await fetcher.fetch(PRODUCTS)


async def test_the_installed_app_makes_no_request_to_coinbase(desktop: list[str]) -> None:
    await _try_everything()
    definitions, unconfigured = definitions_from_settings(get_settings())
    assert {d.provider_id for d in definitions} & {"coinbase_exchange", "alpaca"} == set()
    assert "coinbase_exchange" not in unconfigured  # not offered either
    assert desktop == []


async def test_the_installed_app_makes_no_request_to_any_instrument_list(
    desktop: list[str],
) -> None:
    config = load_instrument_master_config(SRC.parents[2] / "config" / "instrument_master.yaml")
    urls = [source.default_url for source in config.sources.values() if source.default_url]
    urls += ["https://data.sec.gov/submissions/CIK1.json", "https://home.treasury.gov/x"]
    hosts = {urlsplit(url).hostname or "" for url in urls}
    assert hosts >= {
        "www.nasdaqtrader.com",
        "www.sec.gov",
        "www.iso20022.org",
        "data-api.ecb.europa.eu",
        "api.fiscaldata.treasury.gov",
    }
    async with HttpDirectoryFetcher(allowed_hosts=hosts, user_agent="test") as fetcher:
        for url in urls:
            with pytest.raises(FetchError, match="switched off"):
                await fetcher.fetch(url)
    assert desktop == []
    refuse_in_installed_app("https://www.ecb.europa.eu/rss/press.html")  # its news stays


async def test_the_installed_apps_instrument_refresh_asks_no_source_at_all(
    desktop: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    async def refresh(*args: Any, **_kwargs: Any) -> list[Any]:
        asked.extend(args[4])
        return []

    monkeypatch.setattr("trading_platform.instruments.master_service.refresh_sources", refresh)
    with pytest.raises(NothingLoaded):
        await refresh_instrument_list(None)  # type: ignore[arg-type]
    assert asked == []
    assert desktop == []


async def test_the_installed_app_has_no_alpaca_or_fred_key_to_make_a_request_with(
    desktop: list[str],
) -> None:
    """Both need a key for every request, and there the keys do not exist, wherever they are set."""

    names = [*registry.ALPACA_CREDENTIALS, "FRED_API_KEY"]
    assert read_provider_credentials(names) == {}
    assert not any(provider_credentials_present(names).values())
    assert not registry.has_adapter("alpaca") and registry.build_adapter("alpaca") is None
    assert _alpaca_assets_source() is None  # "load the instrument list" asks this
    assert sec_user_agent() is None  # and without it nothing contacts the SEC
    # nothing in the app uses the FRED client at all
    users = {
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if "providers.fred" in path.read_text(encoding="utf-8")
        and "providers/fred/" not in path.as_posix()
    }
    assert users == set()
    assert desktop == []


async def test_a_checkout_makes_none_until_the_setting_is_on(
    monkeypatch: pytest.MonkeyPatch, lookups: list[str]
) -> None:
    monkeypatch.setenv("MARKET_DATA_COINBASE_ENABLED", "false")
    await _try_everything()
    assert lookups == []
    monkeypatch.setenv("MARKET_DATA_COINBASE_ENABLED", "true")
    get_settings.cache_clear()
    refuse_coinbase(PRODUCTS)
    assert registry.has_adapter("coinbase_exchange")


def test_the_reason_shown_says_there_is_no_source_not_that_a_key_is_missing(
    desktop: list[str],
) -> None:
    resolver = MarketDataResolver(source_policy(), ResolverConfig(alpaca_configured=True))
    for kind, mic, reason in (
        (InstrumentType.CRYPTO_SPOT_PAIR, None, NO_CRYPTO),
        (InstrumentType.EQUITY_COMMON, "XNAS", NO_STOCKS),
    ):
        decision = resolver.resolve(
            InstrumentContext(instrument_type=kind, market_mic=mic),
            data_kind=DataKind.BARS,
            purpose=MarketDataPurpose.CHART,
            deployment_mode=DeploymentMode.LOCAL_PERSONAL,
        )
        assert (decision.available, decision.reason) == (False, reason)


@pytest.mark.parametrize(
    "url", ["wss://ws-feed.exchange.coinbase.com", "https://API.Coinbase.com./x", PRODUCTS]
)
def test_every_coinbase_host_is_known(url: str, desktop: list[str]) -> None:
    with pytest.raises(CoinbaseOffError):
        refuse_coinbase(url)
    refuse_coinbase("https://notcoinbase.com")
    refuse_coinbase("http://127.0.0.1:9")


def test_no_other_module_knows_a_coinbase_address() -> None:
    """A new client must be added here, and to ``_try_everything``."""

    found = {
        path.relative_to(SRC / "trading_platform").as_posix()
        for path in SRC.rglob("*.py")
        if "coinbase.com" in path.read_text(encoding="utf-8")
    }
    assert found == {
        "data_sources/coinbase_gate.py",
        "data_sources/providers/coinbase/__init__.py",
        "data_sources/providers/coinbase/models.py",
        "data_sources/providers/coinbase/rest.py",
        "data_sources/providers/coinbase/websocket.py",
        "marketdata/providers/coinbase_exchange.py",
        "marketdata/providers/coinbase_ws_transport.py",
    }
