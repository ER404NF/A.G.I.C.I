"""FRED/ALFRED macro data adapter.

Source: spec/milestones/M00.md M0.10 (Macroeconomic data — FRED/ALFRED).

M0.10.1 Why selected: FRED is a convenient canonical adapter for large
amounts of US and international macro data. ALFRED support (vintage-aware
queries) is critical for historically correct backtests because
macroeconomic series are revised after first release.

Reverified 2026-09-13 against
https://fred.stlouisfed.org/docs/api/fred/series_observations.html
(REV-PACKAGES is not the right item for this — FRED has no dedicated
REVERIFY_QUEUE entry, so this reverification is recorded here instead):
base URL, required `api_key`/`series_id` parameters, and the
`realtime_start`/`realtime_end`/`vintage_dates` parameters all still match
this milestone's research-time assumptions. The series_observations page states no rate limit;
the FRED errors page (https://fred.stlouisfed.org/docs/api/fred/errors.html, read 2026-11-03) does:
up to 120 requests per minute before a 429, and not complying can mean a temporary block. The
adapter therefore limits itself to 100 a minute (``FRED_SAFE_REQUESTS_PER_MINUTE``) and also relies
on the documented vintage-dates quota (55-2000 depending on format) where relevant.
"""
