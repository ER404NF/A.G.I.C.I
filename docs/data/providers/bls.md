# BLS (Bureau of Labor Statistics)

**Purpose:** Direct-source US labor/inflation series (vs. FRED's
aggregation).
**Cost:** Free.
**Rights/usage limitations:** Registration free but optional; higher
quota with a registration key.
**Account creation:** Optional free v2 registration (`BLS_REGISTRATION_KEY`).
**Authentication:** `registrationkey` field in the POST body (optional).
**Base URLs:** `https://api.bls.gov/publicAPI/v2/timeseries/data/`
**Example request:** `POST` with `{"seriesid": [...], "startyear": "2025", "endyear": "2026"}`
**Example response location:** `apps/api/tests/fixtures/data/bls/`
**Rate limits:** Unregistered 25 series/req, 25 daily queries; registered 50 series, 500 daily queries; 50 requests/10 s (M0.11.2). The adapter limits itself to 40 requests/10 s and to a DAILY BUDGET (20 unregistered, 450 registered, `DailyRequestBudget`); an empty budget raises `QuotaExhausted` with the reset time (M0.46: wait for the reset or use the cached/FRED equivalent).
**Coverage:** US labor/inflation series; monthly period codes only
(M01-M12) implemented — M13/quarterly/semiannual/annual explicitly
rejected rather than guessed at.
**Known gaps:** No vintage/revision metadata from BLS itself —
`ingested_at` is a required caller argument, not fetched.
**Canonical mapping:** `providers/bls/mapper.py` → `MacroObservation`,
`source="bls"`.
**Retry policy:** Wired through `data_sources/http.py` (`ProviderHttp`): safe reads only, the M0.39 schedule (immediate, +1, +2, +4, +8 s plus jitter), `Retry-After` honoured and capped at 30 s, 401/403 never retried. The timeseries POST only reads, so it is declared `safe_read` and is retried; every attempt spends from the daily budget.
**Cache policy:** Not built: BLS values are re-fetched (revisions occur, M0.38).
**Point-in-time concerns:** `vintage_start=ingested_at`,
`vintage_end=9999-12-31` (open-ended) — BLS has no vintage concept of
its own to reuse.
**Health check:** `BlsLaborDataProvider.health()` — one series, one year, one request, no retry. It spends one query of the daily budget, so it runs before a batch, not on a timer. Tested against a mock transport only: BLS is not requested while the contact-address question is open (OWNER-ACTIONS #1).
**Tests:** `apps/api/tests/unit/providers/bls/`
**Official documentation URLs:**
`bls.gov/developers/api_signature_v2.htm`
**Last verified date:** 2026-09-13
