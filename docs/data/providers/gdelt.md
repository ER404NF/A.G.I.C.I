# GDELT (DOC 2.0)

**Purpose:** General global news discovery.
**Cost:** Free, no authentication.
**Rights/usage limitations:** Discovery only — never a substitute for
licensed full-text journalism; discovering a URL grants no reproduction
rights to the linked publisher's content.
**Account creation:** None.
**Authentication:** None.
**Base URLs:** `https://api.gdeltproject.org/api/v2/doc/doc`
**Example request:**
`GET ?query=Apple&mode=artlist&maxrecords=100&timespan=24h&sort=datedesc&format=json`
(domain filter: `query="Federal Reserve" domainis:reuters.com`)
**Example response location:** `apps/api/tests/fixtures/data/gdelt/`
(built from a live-confirmed real response)
**Rate limits:** None formally documented; observed a transient 429 on
one fetch attempt during development — no fixed limit invented.
**Coverage:** Broad multilingual global news discovery.
**Known gaps:** None known.
**Canonical mapping:** `providers/gdelt/mapper.py` → `NewsEventItem`,
always `trust_class=TIER_C_OPEN_AGGREGATOR`, `source="gdelt"`. Dedup
(`providers/gdelt/dedup.py`): `SHA256(normalized_url)` primary key, plus
fuzzy headline+time-window matching.
**Retry policy:** Wired through `data_sources/http.py` (`ProviderHttp`): safe reads only, the M0.39 schedule (immediate, +1, +2, +4, +8 s plus jitter), `Retry-After` honoured and capped at 30 s, 401/403 never retried.
**Cache policy:** Not built (news metadata should be stored at first observation, M0.38).
**Point-in-time concerns:** `first_seen_at`/`ingested_at` required
arguments, never defaulted.
**Health check:** `GdeltNewsProvider.health()` — one article from the last 15 minutes, no retry. Live: UP on 2026-11-03 but SLOW (21.9 s for one article); the 30 s timeout held.
**Tests:** `apps/api/tests/unit/providers/gdelt/`
**Official documentation URLs:**
`blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/`
**Last verified date:** 2026-09-13 — confirmed live, matches spec, no
drift found.
