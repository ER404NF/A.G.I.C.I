# Frankfurter

**Purpose:** Open-source, no-key FX convenience fallback (backed by
multiple central-bank providers).
**Cost:** Free, no authentication.
**Rights/usage limitations:** Aggregator — canonical records must retain
their own provenance (`source="frankfurter"`, never `"ecb"`).
**Account creation:** None.
**Authentication:** None.
**Base URLs:** `https://api.frankfurter.dev/v2`
**Example request:** `GET /rates?base=usd`, `GET /rate/USD/EUR?date=2026-09-01`
**Example response location:** `apps/api/tests/fixtures/data/frankfurter/`
(built from a **live-confirmed** real response, not the spec's implied shape)
**Rate limits:** "Requests are rate-limited to prevent abuse, but there are no monthly or daily caps" (frankfurter.dev FAQ, read 2026-11-03); no number is published, so none is invented.
**Coverage:** Broad currency list vs. any base currency.
**Known gaps:** None known beyond the shape drift already corrected.
**Canonical mapping:** `providers/frankfurter/mapper.py` →
`MacroObservation`, `series_id="FRANKFURTER_FX_{CCY}_{BASE}"`.
**Retry policy:** Wired through `data_sources/http.py` (`ProviderHttp`): safe reads only, the M0.39 schedule (immediate, +1, +2, +4, +8 s plus jitter), `Retry-After` honoured and capped at 30 s, 401/403 never retried.
**Cache policy:** Not built.
**Point-in-time concerns:** `vintage_start=retrieved_at` (required),
`vintage_end=9999-12-31`. Each currency in a response carries its own
`date` — different currencies can be as-of different days in the same
API call, confirmed live.
**Health check:** `FrankfurterFxProvider.health()` — one pair (`/rate/EUR/USD`), no retry. Live: UP on 2026-11-03.
**Tests:** `apps/api/tests/unit/providers/frankfurter/`
**Official documentation URLs:** `frankfurter.dev`
**Last verified date:** 2026-09-13 — **real API drift found**: v2's
actual response is a flat array of `{date,base,quote,rate}` objects, not
the classic `{base,date,rates:{...}}` wrapper the frozen research
implies. Implementation follows the confirmed live shape.
