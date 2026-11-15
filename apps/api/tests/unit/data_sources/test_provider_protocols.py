"""Verifies the Protocol claims in provider_protocols.py against the real
provider classes via isinstance() (runtime_checkable Protocols check shape,
not inheritance) — catches the docstring drifting from reality."""

from trading_platform.data_sources.provider_protocols import (
    FilingsProvider,
    FundDataProvider,
    MarketDataProvider,
    NewsProvider,
    QuoteProvider,
)
from trading_platform.data_sources.providers.alpaca.client import AlpacaMarketDataProvider
from trading_platform.data_sources.providers.coinbase.client import CoinbaseMarketDataProvider
from trading_platform.data_sources.providers.fedrss.client import FedRssNewsProvider
from trading_platform.data_sources.providers.gdelt.client import GdeltNewsProvider
from trading_platform.data_sources.providers.sec.client import SecEdgarProvider


def test_alpaca_satisfies_market_data_and_quote_provider() -> None:
    assert isinstance(
        AlpacaMarketDataProvider.__new__(AlpacaMarketDataProvider), MarketDataProvider
    )
    assert isinstance(AlpacaMarketDataProvider.__new__(AlpacaMarketDataProvider), QuoteProvider)


def test_coinbase_satisfies_market_data_provider_but_not_quote_provider() -> None:
    coinbase = CoinbaseMarketDataProvider.__new__(CoinbaseMarketDataProvider)
    assert isinstance(coinbase, MarketDataProvider)
    assert not isinstance(coinbase, QuoteProvider)  # Coinbase has no get_latest_quote


def test_sec_satisfies_filings_and_fund_data_provider() -> None:
    sec = SecEdgarProvider.__new__(SecEdgarProvider)
    assert isinstance(sec, FilingsProvider)
    assert isinstance(sec, FundDataProvider)


def test_fedrss_satisfies_news_provider() -> None:
    assert isinstance(FedRssNewsProvider.__new__(FedRssNewsProvider), NewsProvider)


def test_gdelt_does_not_satisfy_news_provider_due_to_different_method_name() -> None:
    assert not isinstance(GdeltNewsProvider.__new__(GdeltNewsProvider), NewsProvider)
