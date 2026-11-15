# EIA (U.S. Energy Information Administration)

**Purpose:** Energy time series (crude oil, gasoline, natural gas, electricity, inventories, prices).
Use only when a strategy depends on energy-market fundamentals; do not ingest the catalogue (M0.13).
**Cost:** Free.
**Rights/usage limitations:** Free registration for a key; public-domain US government data.
**Account creation:** `https://www.eia.gov/opendata/register.php` (the owner's step, OWNER-ACTIONS #2d).
**Authentication:** `api_key` query parameter (`EIA_API_KEY`); EIA does not read it from headers. It
travels in the URL, so no error, metric or health result in this adapter contains a URL.
**Base URLs:** `https://api.eia.gov/v2/<route>`; bulk files at `https://www.eia.gov/opendata/bulk/`
(no key needed; not used here).
**Example request:**
`GET /v2/electricity/retail-sales/data?api_key=<key>&frequency=monthly&data[]=price&facets[stateid][]=CO&facets[sectorid][]=RES&sort[0][column]=period&sort[0][direction]=desc&offset=0&length=5000`
**Example response location:** `apps/api/tests/fixtures/data/eia/` (documentation-shaped, invented
values).
**Rate limits:** None published. The FAQ: a sustained rate under about 9,000 requests an hour and a
burst under 5 a second should not be throttled; a throttled key is suspended for a short cool-down.
The adapter limits itself to 2 a second (burst 4) and does not retry a refusal. At most 5,000 rows
come back per request; larger answers are paged with `offset` (bounded to 200 pages).
**Coverage:** The route tree and `GET <route>/data` for any dataset, mapped one series at a time
(route + facets + one data column) to `MacroObservation`.
**Known gaps:** Never called against EIA (no key). Dataset-specific row fields are not modelled,
only `period` and the requested column. Hourly (`YYYY-MM-DDTHH`) data is refused, not guessed.
**Canonical mapping:** `providers/eia/mapper.py` -> `MacroObservation`, `source="eia"`; the caller
names the `series_id`; the unit comes from the route's own metadata (`data.<column>.units`).
**Retry policy:** Shared layer; 5xx on the M0.39 schedule, 429 returned as `EiaApiError` with
`retry_after_seconds`.
**Cache policy:** None.
**Point-in-time concerns:** The API returns the latest numbers; `vintage_start` is the retrieval day.
**Health check:** `EiaEnergyDataProvider.health()` -> the root route (metadata only), one request,
no retry.
**Tests:** `apps/api/tests/unit/providers/eia/`
**Official documentation URLs:** `https://www.eia.gov/opendata/documentation.php`,
`https://www.eia.gov/opendata/faqs.php`
**Last verified date:** 2026-11-03 (documentation read; no API call).
