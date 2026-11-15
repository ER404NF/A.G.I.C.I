# US Treasury

**Purpose:** Daily par yield curve rates (government bonds).
**Cost:** Free, no authentication.
**Rights/usage limitations:** Public government data.
**Account creation:** None.
**Authentication:** None.
**Base URLs:** `https://home.treasury.gov`
**Example request:**
`GET /resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve&field_tdr_date_value={year}&page&_format=csv`
**Example response location:** `apps/api/tests/fixtures/data/treasury/`
**Rate limits:** None documented; none invented.
**Coverage:** 14 standard-maturity tenors (1M through 30Y); bank-discount/
coupon-equivalent short-bill columns are intentionally not mapped (M0.14
only lists the standard maturities).
**Known gaps:** Corporate bonds (FINRA TRACE) are explicitly out of
zero-budget scope (M0.14.1) — not implemented.
**Canonical mapping:** `providers/treasury/mapper.py` → new canonical
contract `TreasuryYieldPoint` (M0.14 defines its own schema, distinct
from `MacroObservation`), `source="us_treasury"`.
**Retry policy:** Wired through `data_sources/http.py` (`ProviderHttp`): safe reads only, the M0.39 schedule (immediate, +1, +2, +4, +8 s plus jitter), `Retry-After` honoured and capped at 30 s, 401/403 never retried.
**Cache policy:** Not built: the reference-data job (M4) stores observations.
**Point-in-time concerns:** N/A — a published daily curve is not revised
after the fact the way macro series are.
**Health check:** `TreasuryYieldCurveProvider.health()` — the current year's curve CSV, no retry. Live: UP on 2026-11-03 (2717 points parsed).
**Tests:** `apps/api/tests/unit/providers/treasury/`
**Official documentation URLs:**
`home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve`
**Last verified date:** 2026-09-13
