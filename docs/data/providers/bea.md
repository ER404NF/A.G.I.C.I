# BEA (Bureau of Economic Analysis)

**Purpose:** GDP and the national accounts (NIPA), straight from the source. FRED is the default
adapter for ordinary macro context (M0.12, M0.49); use BEA when source-level detail is needed.
**Cost:** Free.
**Rights/usage limitations:** Free registration; BEA refuses disposable email addresses. Terms of
service are accepted at registration.
**Account creation:** A 36-character UserID from `https://apps.bea.gov/api/signup/`, activated by
the link in the email BEA sends (the owner's step: OWNER-ACTIONS #2c).
**Authentication:** `UserID` query parameter (`BEA_API_KEY`). It travels in the URL, so no error,
metric or health result in this adapter contains a URL.
**Base URLs:** `https://apps.bea.gov/api/data` (the only path; GET only).
**Example request:**
`GET /api/data?UserID=<key>&method=GetData&DatasetName=NIPA&TableName=T10101&Frequency=A,Q&Year=2024,2025&ResultFormat=JSON`
**Example response location:** `apps/api/tests/fixtures/data/bea/` (the guide's documented dataset
list and error shapes; a NIPA result built from the guide's appendix with INVENTED values).
**Rate limits:** Three, per user per minute: 100 requests, 100 MB of data, 30 errors; exceeding one
returns HTTP 429 with `Retry-After` (about 60 s) and API error 7. The adapter limits itself to 80
requests a minute, never asks for `ALL`/`X` years, does not retry errors, and does not retry a 429
(the guide: pause for the timeout). The data-volume and error counters are not tracked.
**Coverage:** Thirteen datasets (NIPA, Regional, GDP by Industry, ITA, IIP, ...). Built: the five
methods' metadata calls and `GetData` for NIPA, mapped to `MacroObservation`.
**Known gaps:** Other datasets' `GetData` shapes (each has its own appendix) are not modelled; only
NIPA is. Never called against BEA (no key); the guide spells the metric column `Metric_Name` while a
live response probably says `METRIC_NAME`, so both are accepted and anything else raises
`ProviderSchemaDrift`.
**Canonical mapping:** `providers/bea/mapper.py` -> `MacroObservation`, `source="bea"`, series id
`BEA_NIPA_<SeriesCode>_<A|Q|M>`, observation date = first day of the period, `(NA)`/`(D)` -> `None`.
**Retry policy:** Shared layer; 5xx on the M0.39 schedule, 429 returned as `BeaThrottled` with the
wait BEA asked for.
**Cache policy:** None. BEA estimates are revised and releases follow BEA's schedule; the guide asks
clients not to poll for unchanged data.
**Point-in-time concerns:** An API call returns the latest vintage only, so `vintage_start` is the
retrieval date (open-ended end). Revisions are therefore visible only as later retrievals.
**Health check:** `BeaMacroDataProvider.health()` -> `GetDatasetList`, one request, no retry; BEA's
own error text (never the key) is reported.
**Tests:** `apps/api/tests/unit/providers/bea/`
**Official documentation URLs:** `https://apps.bea.gov/API/docs/index.htm`;
`https://apps.bea.gov/api/_pdf/bea_web_service_api_user_guide.pdf` (April 20, 2026).
**Last verified date:** 2026-11-03 (documentation read in full for the sections used; no API call).
