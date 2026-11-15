# ECB (Data Portal — daily FX reference rates)

**Purpose:** Daily euro foreign-exchange reference rates.
**Cost:** Free, no authentication.
**Rights/usage limitations:** Official reference rates, not
execution-grade intraday quotes.
**Account creation:** None.
**Authentication:** None.
**Base URLs:** `https://data-api.ecb.europa.eu/service`
**Example request:** `GET /data/EXR/D.USD.EUR.SP00.A?format=jsondata`
(multi-currency: `D.USD+GBP+JPY.EUR.SP00.A`)
**Example response location:** `apps/api/tests/fixtures/data/ecb/`
(⚠️ constructed from the documented SDMX-JSON standard — see the
fixture's own README; live reverification hit HTTP 503 twice on
2026-09-13, so this should be spot-checked against a real response
before relying on it beyond local development)
**Rate limits:** None documented; none invented.
**Coverage:** Daily reference rates for major currencies vs. EUR.
**Known gaps:** Live example response not independently confirmed this
session (503 both times attempted).
**Canonical mapping:** `providers/ecb/mapper.py` → `MacroObservation`
(M0.15 defines no schema of its own; reused rather than inventing one),
`series_id="ECB_FX_{CCY}_EUR"`, `source="ecb"`.
**Retry policy:** Wired through `data_sources/http.py` (`ProviderHttp`): safe reads only, the M0.39 schedule (immediate, +1, +2, +4, +8 s plus jitter), `Retry-After` honoured and capped at 30 s, 401/403 never retried.
**Cache policy:** Not built: ECB reference rates are stored by the reference-data job (M4).
**Point-in-time concerns:** `vintage_start=retrieved_at` (required
argument), `vintage_end=9999-12-31`.
**Health check:** `EcbFxProvider.health()` — the newest USD/EUR observation (`lastNObservations=1`, a documented parameter), one request, no retry. Live: UP (1.3 s) on 2026-11-03.
**Tests:** `apps/api/tests/unit/providers/ecb/`
**Official documentation URLs:** `data.ecb.europa.eu/help/api/data`
**Last verified date:** 2026-11-03 — live, read-only: health UP, 20 USD/GBP observations for 2026-10-20..2026-11-02 parsed through the adapter (the HTTP 503 of 2026-09-13 did not recur). The ECB Data Portal API pages (data.ecb.europa.eu/help/api/data) document `lastNObservations` and state no rate limit.