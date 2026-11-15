# Alpaca (Basic/IEX)

**Purpose:** US equity/ETF real-time (IEX) and historical bars/quotes.
**Cost:** Free (Basic plan).
**Rights/usage limitations:** IEX coverage only — never described as
consolidated SIP data. Free paper trading only, no live brokerage rights
implied.
**Account creation:** Create an Alpaca account (or Paper Only account);
generate API key/secret in the dashboard.
**Authentication:** `APCA-API-KEY-ID` / `APCA-API-SECRET-KEY` headers
(`ALPACA_API_KEY_ID`, `ALPACA_API_SECRET_KEY`).
**Base URLs:** REST `https://data.alpaca.markets`; WebSocket
`wss://stream.data.alpaca.markets/v2/iex` (sandbox:
`wss://stream.data.sandbox.alpaca.markets/v2/iex`).
**Example request:** `GET /v2/stocks/AAPL/bars?timeframe=5Min&start=...&end=...&feed=iex`
**Example response location:** `apps/api/tests/fixtures/data/alpaca/`
**Rate limits:** 200 historical req/min published; adapter self-limits to
180/min (`providers/alpaca/rate_limit.py`).
**Coverage:** US equities/ETFs, IEX-only real-time, historical since 2016.
**Known gaps:** No consolidated SIP coverage; latest 15 minutes
restricted on free historical endpoints.
**Canonical mapping:** `providers/alpaca/mapper.py` → `OHLCVBar`/`Quote`,
`source="alpaca_iex"`.
**Retry policy:** Wired through `data_sources/http.py` (`ProviderHttp`): safe reads only, the M0.39 schedule (immediate, +1, +2, +4, +8 s plus jitter), `Retry-After` honoured and capped at 30 s, 401/403 never retried. Every attempt, a retry too, passes the rate limiter.
**Cache policy:** Historical ranges cached indefinitely once past the
15-minute restricted window (`providers/alpaca/rest.py`).
**Point-in-time concerns:** `received_at` (local receipt) always
distinct from provider `bar_start`/`timestamp`.
**Health check:** `AlpacaMarketDataProvider.health()` — probes a single
latest bar.
**Tests:** `apps/api/tests/unit/providers/alpaca/`
**Official documentation URLs:**
`docs.alpaca.markets/us/docs/about-market-data-api`,
`docs.alpaca.markets/us/docs/real-time-stock-pricing-data`,
`docs.alpaca.markets/us/reference/stockbars`,
`docs.alpaca.markets/us/reference/stockbarsingle-1`
**Last verified date:** 2026-09-13
