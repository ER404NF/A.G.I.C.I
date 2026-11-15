# FRED / ALFRED

**Purpose:** US/international macro data, with vintage-aware
(point-in-time) queries via ALFRED.
**Cost:** Free.
**Rights/usage limitations:** Free account required; no documented
redistribution restriction found.
**Account creation:** Free FRED account + API key.
**Authentication:** `api_key` query parameter (`FRED_API_KEY`).
**Base URLs:** `https://api.stlouisfed.org/fred`
**Example request:** `GET /series/observations?series_id=CPIAUCSL&api_key=...&file_type=json`
**Example response location:** `apps/api/tests/fixtures/data/fred/`
**Rate limits:** Up to 120 requests per minute before a 429; not complying can mean a temporary block (FRED API errors page, https://fred.stlouisfed.org/docs/api/fred/errors.html, read 2026-11-03); a 423 Locked is also documented. The adapter limits itself to 100 a minute (`FRED_SAFE_REQUESTS_PER_MINUTE`).
**Coverage:** Broad US/international macro series catalog
(`config/macro_series.yaml` starter list).
**Known gaps:** Series `unit` metadata is caller-supplied, not fetched
from FRED's own series-metadata endpoint (out of scope for M0.10.4).
**Canonical mapping:** `providers/fred/mapper.py` → `MacroObservation`,
`source="fred"`.
**Retry policy:** Wired through `data_sources/http.py` (`ProviderHttp`): safe reads only, the M0.39 schedule (immediate, +1, +2, +4, +8 s plus jitter), `Retry-After` honoured and capped at 30 s, 401/403 never retried.
**Cache policy:** Not built — M0.38 says re-fetch current/recent ranges
since revisions occur; no cache would be wrong to add naively.
**Point-in-time concerns:** `FredQueryMode.REVISED_RESEARCH` vs
`POINT_IN_TIME` — no default; caller must choose explicitly.
**Health check:** `FredMacroDataProvider.health()` — the newest observation of DGS10 (`limit=1&sort_order=desc`, both documented), one request, no retry. Tested against a mock transport; a live call needs the key (OWNER-ACTIONS #2b). The error it reports is the status or the exception type only, because an httpx message carries the URL and the URL carries the key.
**Tests:** `apps/api/tests/unit/providers/fred/`
**Official documentation URLs:**
`fred.stlouisfed.org/docs/api/fred/series_observations.html`
**Last verified date:** 2026-11-03 — rate limit and the `limit` / `sort_order` parameters read from FRED's own documentation pages (errors; series_observations). The adapter itself has not been called against FRED (no key, OWNER-ACTIONS #2b).
