from datetime import UTC, datetime

from trading_platform.data_sources.contracts import AdjustmentMode
from trading_platform.data_sources.health import ProviderHealth
from trading_platform.data_sources.providers.alpaca.client import AlpacaMarketDataProvider
from trading_platform.data_sources.providers.alpaca.models import AlpacaRawBar, AlpacaRawQuote


def _sample_bar() -> AlpacaRawBar:
    return AlpacaRawBar(
        t=datetime(2026, 9, 10, 13, 30, tzinfo=UTC), o=100, h=101, l=99, c=100.5, v=1000
    )


class FakeRestClient:
    def __init__(self) -> None:
        self.closed = False

    def get_bars_single(self, symbol, timeframe, start, end, *, adjustment="raw"):
        return [_sample_bar()]

    def get_latest_quote(self, symbol):
        return AlpacaRawQuote(
            t=datetime(2026, 9, 10, 13, 31, tzinfo=UTC), ap=100.5, **{"as": 3}, bp=100.4, bs=2
        )

    def get_latest_bar(self, symbol):
        return _sample_bar()

    def health(self, *, probe_symbol="AAPL"):
        self.probed = probe_symbol
        return ProviderHealth(status="UP", checked_at=datetime(2026, 9, 10, 13, 31, tzinfo=UTC))

    def close(self):
        self.closed = True


def test_get_bars_returns_canonical_bars_labelled_alpaca_iex() -> None:
    provider = AlpacaMarketDataProvider("key", "secret", rest_client=FakeRestClient())
    bars = provider.get_bars(
        "US:NASDAQ:AAPL",
        "AAPL",
        "1Min",
        datetime(2026, 9, 10, 13, 30, tzinfo=UTC),
        datetime(2026, 9, 10, 13, 31, tzinfo=UTC),
    )
    assert len(bars) == 1
    assert bars[0].source == "alpaca_iex"
    assert bars[0].adjustment is AdjustmentMode.RAW


def test_get_latest_quote_returns_a_canonical_quote() -> None:
    provider = AlpacaMarketDataProvider("key", "secret", rest_client=FakeRestClient())
    quote = provider.get_latest_quote("US:NASDAQ:AAPL", "AAPL")
    assert quote.instrument_id == "US:NASDAQ:AAPL"
    assert quote.source == "alpaca_iex"


def test_health_is_the_rest_clients_single_request_probe() -> None:
    rest = FakeRestClient()
    provider = AlpacaMarketDataProvider("key", "secret", rest_client=rest)
    assert provider.health().status == "UP"
    assert rest.probed == "AAPL"
    provider.health(probe_symbol="MSFT")
    assert rest.probed == "MSFT"


def test_close_delegates_to_rest_client() -> None:
    fake_rest = FakeRestClient()
    provider = AlpacaMarketDataProvider("key", "secret", rest_client=fake_rest)
    provider.close()
    assert fake_rest.closed is True


def test_context_manager_closes_on_exit() -> None:
    fake_rest = FakeRestClient()
    with AlpacaMarketDataProvider("key", "secret", rest_client=fake_rest):
        pass
    assert fake_rest.closed is True
