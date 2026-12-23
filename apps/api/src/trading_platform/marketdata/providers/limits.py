"""Machine-readable source limitations (M4.1 "Sources", M4.2 zero-budget matrix).

Each entry says where its numbers come from (``provenance``), because they do not all have the same
standing:

* Alpaca Basic: read from Alpaca's own documentation on 2026-11-05 ("About Market Data API" plan
  table, "Historical bars", "WebSocket Stream"). The service itself has not been called from this
  build: that needs the owner's keys (OWNER-ACTIONS 2);
* Coinbase Exchange: the request rate its documentation states (public endpoints, 10 requests per
  second per IP, bursts up to 15; read 2026-11-03); its adapter has been run against the live
  public service;
* Yahoo: still the project's ASSUMPTION from the specification, never checked against anything.

All of it is data a person can correct in one place, not a guarantee. Code that must respect a limit
(subscription budget, rate limiter, backfill planner, repair status) reads it from here instead of
carrying its own copy.
"""

from __future__ import annotations

from dataclasses import dataclass

from trading_platform.marketdata.enums import MarketDataQuality

DATA_RIGHTS_UNREVIEWED = (
    "Provider terms have NOT been reviewed by this project: personal local research and display "
    "only; do not redistribute; verify the current terms before any other use."
)


@dataclass(frozen=True)
class SourceLimits:
    provider_id: str
    quality: MarketDataQuality
    coverage: str  # what the feed actually covers
    max_live_symbols: int | None  # provider ceiling for simultaneous streamed symbols
    history_start: str | None  # earliest date the provider serves, ISO date
    historical_requests_per_minute: int | None
    recent_history_restriction_minutes: int | None  # newest data withheld from historical calls
    intraday_history_days: int | None  # how far back intraday bars go (yfinance: 60)
    max_candles_per_request: int | None  # Coinbase: 300
    consolidated: bool  # False: a single venue, not the whole market
    official: bool  # False: personal/unofficial use only
    data_rights: str = DATA_RIGHTS_UNREVIEWED  # what may be done with the data
    provenance: str = "assumed from the project specification; never checked against the provider"


ALPACA_BASIC_IEX = SourceLimits(
    provider_id="alpaca",
    quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
    coverage="IEX only (not the consolidated SIP tape)",
    max_live_symbols=30,  # plan table: "Websocket subscriptions 30 symbols"
    # the documentation says "since 2016" without a day: 2016-01-01 is the earliest date that can
    # mean, so a request before it is refused and one after it is simply tried
    history_start="2016-01-01",
    historical_requests_per_minute=200,  # plan table: "API calls 200/min"
    recent_history_restriction_minutes=15,  # plan table: "latest 15 minutes" not served
    intraday_history_days=None,
    max_candles_per_request=None,  # not a candle cap: `limit` is 1-10000 per page, paged by token
    consolidated=False,
    official=True,
    provenance=(
        "Alpaca documentation (About Market Data API, Historical bars, WebSocket Stream), read "
        "2026-11-05; the live service has not been called (needs keys, OWNER-ACTIONS 2)"
    ),
)

COINBASE_EXCHANGE_PUBLIC = SourceLimits(
    provider_id="coinbase_exchange",
    quality=MarketDataQuality.EXCHANGE_PUBLIC_LIVE,
    coverage="Coinbase Exchange order books only, no credentials for public data",
    max_live_symbols=None,
    history_start=None,
    historical_requests_per_minute=600,  # 10 requests per second per IP (documented); bursts to 15
    recent_history_restriction_minutes=None,
    intraday_history_days=None,
    max_candles_per_request=300,
    consolidated=False,
    official=True,
    provenance=(
        "Coinbase documentation (public endpoints: 10 requests per second per IP, bursts to 15), "
        "read 2026-11-03; the adapter has been run against the live public service"
    ),
)

TIINGO_FX = SourceLimits(
    provider_id="tiingo",
    quality=MarketDataQuality.FREE_EXCHANGE_LIMITED,
    coverage="Tiingo forex top-of-book (bid and ask), and recent candles of their middle price",
    max_live_symbols=None,
    history_start=None,
    historical_requests_per_minute=None,
    recent_history_restriction_minutes=None,
    intraday_history_days=None,
    max_candles_per_request=None,
    consolidated=False,
    official=True,
    provenance=(
        "Tiingo documentation (forex, websockets/forex, general/connecting, pricing: 50 requests "
        "an hour on the free plan), read 2026-12-23; not yet tried with a real token"
    ),
)

YAHOO_YFINANCE = SourceLimits(
    provider_id="yahoo_yfinance",
    quality=MarketDataQuality.UNOFFICIAL_PERSONAL,
    coverage="unofficial personal-use scraper; not Borsa Istanbul data",
    max_live_symbols=None,
    history_start=None,
    historical_requests_per_minute=None,
    recent_history_restriction_minutes=None,
    intraday_history_days=60,
    max_candles_per_request=None,
    consolidated=False,
    official=False,
)

SOURCE_LIMITS: dict[str, SourceLimits] = {
    limits.provider_id: limits
    for limits in (ALPACA_BASIC_IEX, COINBASE_EXCHANGE_PUBLIC, TIINGO_FX, YAHOO_YFINANCE)
}
