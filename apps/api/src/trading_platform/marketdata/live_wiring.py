"""Build the live runtime from configuration (CLOSEOUT 04-03; ADR-0082).

Which providers stream is decided here, from what is configured, never from a request:

* **Coinbase Exchange** (public market data, no key): always defined.
* **Alpaca Basic IEX**: defined only when both keys are configured (``read_provider_credentials``).
  Without them the runtime reports ``alpaca: <why>`` under ``unconfigured`` instead of pretending.

The symbol ceiling is the project's own (M4.16: the application stays below the provider's limit).
Alpaca's provider limit is the documented 30 (``SOURCE_LIMITS``); Coinbase documents no per-socket
product limit that this project has verified, so none is invented: its provider ceiling equals the
application ceiling.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from trading_platform.core.clock import SystemClock
from trading_platform.core.config import Settings, read_provider_credentials
from trading_platform.marketdata.bus import MarketDataBus
from trading_platform.marketdata.enums import SessionKind
from trading_platform.marketdata.gap_scanner import GapRepairScanner
from trading_platform.marketdata.lease import LiveManagerLease
from trading_platform.marketdata.live_manager import Normalizer
from trading_platform.marketdata.live_runtime import (
    LiveMarketRuntime,
    RuntimeTimings,
    StreamDefinition,
)
from trading_platform.marketdata.parquet_store import BARS_SUBPATH, HistoricalBarStore
from trading_platform.marketdata.providers import registry
from trading_platform.marketdata.providers.alpaca_ws_transport import AlpacaWsTransport
from trading_platform.marketdata.providers.coinbase_ws_transport import CoinbaseWsTransport
from trading_platform.marketdata.providers.limits import SOURCE_LIMITS
from trading_platform.marketdata.providers.messages import AlpacaNormalizer, CoinbaseNormalizer

COINBASE_FEED = "ws"  # what CoinbaseNormalizer stamps on its events
ALPACA_FEED = "iex"


def coinbase_definition(app_max: int) -> StreamDefinition:
    def normalizer(
        lookup: Callable[[str], uuid.UUID | None], clock_ns: Callable[[], int]
    ) -> Normalizer:
        return CoinbaseNormalizer(lookup, clock_ns=clock_ns)

    return StreamDefinition(
        provider_id="coinbase_exchange",
        feed_id=COINBASE_FEED,
        transport_factory=CoinbaseWsTransport,
        normalizer_factory=normalizer,
        provider_max=app_max,
        app_max=app_max,
        build_bars_from_trades=True,  # Coinbase sends trades, not bars
        session_of=lambda _ns: SessionKind.CONTINUOUS_24_7,  # an exchange that never closes
    )


def alpaca_definition(
    key_id: str, secret_key: str, app_max: int, *, url: str | None = None
) -> StreamDefinition:
    provider_max = SOURCE_LIMITS["alpaca"].max_live_symbols or app_max

    def transport() -> AlpacaWsTransport:
        if url is None:
            return AlpacaWsTransport(key_id, secret_key)
        return AlpacaWsTransport(key_id, secret_key, url=url)

    def normalizer(
        lookup: Callable[[str], uuid.UUID | None], clock_ns: Callable[[], int]
    ) -> Normalizer:
        return AlpacaNormalizer(lookup, feed_id=ALPACA_FEED, clock_ns=clock_ns)

    return StreamDefinition(
        provider_id="alpaca",
        feed_id=ALPACA_FEED,
        transport_factory=transport,
        normalizer_factory=normalizer,
        provider_max=provider_max,
        app_max=min(app_max, provider_max),
        build_bars_from_trades=False,  # Alpaca sends its own minute bars (and revisions)
    )


def definitions_from_settings(settings: Settings) -> tuple[list[StreamDefinition], dict[str, str]]:
    """The streams this process may run, and why any provider is missing."""

    app_max = settings.market_data_live_max_symbols
    definitions = [coinbase_definition(app_max)]
    unconfigured: dict[str, str] = {}
    keys = read_provider_credentials(registry.ALPACA_CREDENTIALS)
    if len(keys) == len(registry.ALPACA_CREDENTIALS):
        definitions.append(
            alpaca_definition(
                keys["ALPACA_API_KEY_ID"].get_secret_value(),
                keys["ALPACA_API_SECRET_KEY"].get_secret_value(),
                app_max,
            )
        )
    else:
        unconfigured["alpaca"] = registry.unavailable_reason("alpaca") or "not configured"
    return definitions, unconfigured


def build_live_runtime(
    settings: Settings,
    *,
    engine: AsyncEngine,
    session_factory: async_sessionmaker,  # type: ignore[type-arg]
    bus: MarketDataBus,
) -> LiveMarketRuntime:
    definitions, unconfigured = definitions_from_settings(settings)
    return LiveMarketRuntime(
        definitions=definitions,
        unconfigured=unconfigured,
        bus=bus,
        lease=LiveManagerLease(engine),
        session_factory=session_factory,
        store=HistoricalBarStore(settings.data.root.joinpath(*BARS_SUBPATH)),
        clock_ns=time.time_ns,
        timings=RuntimeTimings(
            idle_close_seconds=settings.market_data_live_idle_close_seconds,
            gap_scan_seconds=settings.market_data_gap_scan_seconds,
        ),
        gap_scanner=GapRepairScanner(session_factory=session_factory, clock=SystemClock()),
    )
