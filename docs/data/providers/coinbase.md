# Coinbase (Exchange / Advanced Trade public data)

**Purpose:** Crypto market data — public WebSocket feed and REST candles.
**Cost:** Free, no authentication for public endpoints.
**Rights/usage limitations:** Public market data only; no
redistribution rights implied.
**Account creation:** None.
**Authentication:** None.
**Base URLs:** REST `https://api.coinbase.com/api/v3/brokerage`;
WebSocket `wss://ws-feed.exchange.coinbase.com` (sandbox:
`wss://ws-feed-public.sandbox.exchange.coinbase.com`).
**Example request:**
`GET /market/products/{product_id}/candles?start=...&end=...&granularity=ONE_MINUTE`
**Example response location:** `apps/api/tests/fixtures/data/coinbase/`
**Rate limits:** None documented; none invented.
**Coverage:** Public candles for any listed product; other M0.18.5-listed
endpoints (`/market/products`, ticker, product book) not individually
confirmed live — only candles was.
**Known gaps:** Live WebSocket I/O loop not implemented (no async
runtime yet) — only the reconnect/dedup/sequence-gap logic, as pure
state machines.
**Canonical mapping:** `providers/coinbase/mapper.py` → `OHLCVBar`,
`source="coinbase"`. Facade method named `get_bars` (not `get_candles`)
to match `MarketDataProvider`'s shared protocol alongside Alpaca.
**Retry policy:** Wired through `data_sources/http.py` (`ProviderHttp`): safe reads only, the M0.39 schedule (immediate, +1, +2, +4, +8 s plus jitter), `Retry-After` honoured and capped at 30 s, 401/403 never retried.
**Cache policy:** Not built: closed candles are immutable but are stored by M4, not cached here.
**Point-in-time concerns:** N/A — candles are immutable once closed.
**Health check:** `CoinbaseMarketDataProvider.health()` — probes a
single 1-minute BTC-USD candle.
**Tests:** `apps/api/tests/unit/providers/coinbase/`
**Official documentation URLs:**
`docs.cdp.coinbase.com/exchange/websocket-feed/overview`,
`docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/public/get-public-product-candles`
**Last verified date:** 2026-09-13
