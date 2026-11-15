# Twelve Data (Basic)

**Purpose:** Optional, quota-limited intraday FX/equity/crypto fallback.
**Cost:** Free (Basic plan), tightly quota-limited.
**Rights/usage limitations:** Never the backbone for hundreds of
symbols; temporary gap-filling / cross-checking only.
**Account creation:** Free account + API key.
**Authentication:** `Authorization: apikey <key>` header (the docs' recommended method; `apikey=` in the query is also accepted and is NOT used here, so the key is never in a URL). Env `TWELVE_DATA_API_KEY`.
**Base URLs:** REST `https://api.twelvedata.com`; WebSocket `wss://ws.twelvedata.com` (not used).
**Example request:** `GET https://api.twelvedata.com/time_series?symbol=EUR/USD&interval=1min&outputsize=30&adjust=none&timezone=UTC&order=asc` with the `Authorization: apikey <key>` header.
**Example response location:** `apps/api/tests/fixtures/data/twelvedata/` (documentation-shaped, invented values).
**Rate limits:** Plan-dependent; the project assumes Basic: 8 credits/minute, 800 credits/day, 80 reserved (`TwelveDataCreditBudget`, spent BEFORE every request). One credit per symbol per time-series request and one per `/api_usage`. The account's real limits come from `/api_usage`.
**Coverage:** `GET /time_series` (intraday only in the mapper) and `GET /api_usage`.
**Known gaps:** Never called against Twelve Data (no key, OWNER-ACTIONS #2e); the WebSocket, quote, price and reference-data endpoints are not built; daily and longer bars are refused by the mapper. `config/data_sources.yaml`'s `twelve_data` stays `enabled: false` until the owner opts in.
**Canonical mapping:** `providers/twelvedata/mapper.py` -> `OHLCVBar`, `source="twelve_data"`, raw (unadjusted), UTC.
**Retry policy:** None, deliberately: a retry would spend credits again. The shared layer is given `NO_RETRY`; a 429 is reported with its `Retry-After`.
**Cache policy:** None in the adapter; callers should cache (the docs recommend it) and use the cheapest interval/outputsize they need.
**Point-in-time concerns:** N/A.
**Health check:** `TwelveDataMarketDataProvider.health()` -> `/api_usage` (one credit), on demand only (M0.37). A spend the budget refuses is reported DOWN with the budget status and nothing is sent.
**Tests:** `apps/api/tests/unit/providers/twelvedata/`
**Official documentation URLs:** `https://twelvedata.com/docs` (llms.txt: `/docs/llms/introduction.md`, `/docs/llms/market-data/time-series.md`, `/docs/llms/advanced/api-usage.md`).
**Last verified date:** 2026-11-03 (documentation read; no API call, no key).

**Built (2026-11-03):** `providers/twelvedata/rest.py` (time_series, api_usage), `models.py` (strict, unknown fields refused), `mapper.py` (intraday only: a daily bar is an exchange-local date, not an instant, so it raises; a bar with no volume is mapped with 0.0 and the facade says `volume_available=False`), `client.py`. Time series are requested raw (`adjust=none`), in UTC, ascending. Plan limits come from the account (`/api_usage`), the 8/800 numbers are the project's Basic-plan assumption. Tests: `apps/api/tests/unit/providers/twelvedata/`.
