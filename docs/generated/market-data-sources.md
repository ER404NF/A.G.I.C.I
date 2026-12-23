
# Market-data sources (generated)

Generated from `marketdata/providers/policy.py`, `providers/limits.py` and the adapter registry. Do
not edit by hand:

cd apps/api && uv run python ../../scripts/generate_market_data_sources.py

* **Alpaca's adapter is built but has never been run against the live service**: that needs the
  owner's keys. Its limits were read from Alpaca's documentation on 2026-11-05 (see "Limits
  source"); nothing about them has been confirmed by calling Alpaca. Coinbase Exchange's REST
  candles and public WebSocket were run against the live service (2026-10-09, 2026-11-03); its
  request rate is the one Coinbase documents (10 requests per second per IP).
* **Tiingo (forex) is for the chart only and held in memory only** (`TiingoFxTransport`,
  `TiingoFxHistory`), so the adapter column, which lists adapters that store candles, says none. It
  has never been run against the live service (needs a token).
* **yfinance's limits are assumptions** taken from the project specification and were never
  verified against the provider.
* **Execution is denied for every provider.** Paper and live execution purposes are not allowed in
  M4 for any source, whatever its quality.
* **Reference data is not a price.** ECB and U.S. Treasury observations are dated reference values,
  never quotes or bar data.
* **Unofficial is never official.** yfinance is labeled `UNOFFICIAL_PERSONAL` and is never presented
  as official Borsa Istanbul data.

| Provider | Quality | Default | Purposes | Deployment | Adapter | Limits | Limits source | Data rights |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `alpaca` | FREE_EXCHANGE_LIMITED | enabled | BACKTEST, CHART, LATEST_UI, RESEARCH | LOCAL_PERSONAL, PUBLIC | built in: REST bars (`AlpacaMarketDataProvider`) and WebSocket stream (`AlpacaWsTransport`); needs the owner's keys; never run against the live service | IEX only (not the consolidated SIP tape); 30 live symbols; history from 2016-01-01; 200 historical requests/min; newest 15 min withheld; not consolidated | Alpaca documentation (About Market Data API, Historical bars, WebSocket Stream), read 2026-11-05; the live service has not been called (needs keys, OWNER-ACTIONS 2) | Provider terms have NOT been reviewed by this project: personal local research and display only; do not redistribute; verify the current terms before any other use. |
| `tiingo` | FREE_EXCHANGE_LIMITED | disabled | CHART, LATEST_UI | LOCAL_PERSONAL | none in this build | Tiingo forex top-of-book (bid and ask), and recent candles of their middle price; not consolidated | Tiingo documentation (forex, websockets/forex, general/connecting, pricing: 50 requests an hour on the free plan), read 2026-12-23; not yet tried with a real token | Provider terms have NOT been reviewed by this project: personal local research and display only; do not redistribute; verify the current terms before any other use. |
| `coinbase_exchange` | EXCHANGE_PUBLIC_LIVE | disabled | BACKTEST, CHART, LATEST_UI, RESEARCH | LOCAL_PERSONAL, PUBLIC | built in: REST candles (`CoinbaseExchangeProvider`) and public WebSocket (`CoinbaseWsTransport`); no keys; run against the live service | Coinbase Exchange order books only, no credentials for public data; 600 historical requests/min; 300 candles/request; not consolidated | Coinbase documentation (public endpoints: 10 requests per second per IP, bursts to 15), read 2026-11-03; the adapter has been run against the live public service | Provider terms have NOT been reviewed by this project: personal local research and display only; do not redistribute; verify the current terms before any other use. |
| `yahoo_yfinance` | UNOFFICIAL_PERSONAL | disabled | CHART, RESEARCH | LOCAL_PERSONAL | none in this build | unofficial personal-use scraper; not Borsa Istanbul data; intraday history 60 days; not consolidated | assumed from the project specification; never checked against the provider | Provider terms have NOT been reviewed by this project: personal local research and display only; do not redistribute; verify the current terms before any other use. |
| `borsa_istanbul_import` | OFFICIAL_DELAYED_MANUAL | enabled | CHART, RESEARCH | LOCAL_PERSONAL, PUBLIC | none in this build | none recorded | none recorded | not recorded: terms not reviewed |
| `ecb` | OFFICIAL_REFERENCE | enabled | REFERENCE_ANALYSIS, RESEARCH | LOCAL_PERSONAL, PUBLIC | none in this build | none recorded | none recorded | not recorded: terms not reviewed |
| `us_treasury` | OFFICIAL_REFERENCE | enabled | REFERENCE_ANALYSIS, RESEARCH | LOCAL_PERSONAL, PUBLIC | none in this build | none recorded | none recorded | not recorded: terms not reviewed |
