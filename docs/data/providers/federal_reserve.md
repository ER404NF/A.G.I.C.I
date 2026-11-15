# Federal Reserve (RSS)

**Purpose:** Primary monetary-policy news — press releases, monetary
policy, speeches, testimony, policy rates.
**Cost:** Free, no authentication.
**Rights/usage limitations:** Official government content.
**Account creation:** None.
**Authentication:** None.
**Base URLs:** `https://www.federalreserve.gov`
**Example request:** `GET /feeds/press_monetary.xml`
**Example response location:** `apps/api/tests/fixtures/data/fedrss/`
(built from a live-confirmed real response)
**Rate limits:** None documented; none invented.
**Coverage:** Press releases, monetary policy, speeches, testimony,
policy rates, H.15 selected interest rates. H.10 (foreign exchange) feed
not individually confirmed this session.
**Known gaps:** None known for the confirmed feeds.
**Canonical mapping:** `providers/fedrss/mapper.py` → `NewsEventItem`,
always `trust_class=TIER_A_PRIMARY_OFFICIAL`, `source="federal_reserve"`
— outranks any article merely reporting on the same release (provider
precedence, M0.20).
**Retry policy:** Wired through `data_sources/http.py` (`ProviderHttp`): safe reads only, the M0.39 schedule (immediate, +1, +2, +4, +8 s plus jitter), `Retry-After` honoured and capped at 30 s, 401/403 never retried.
**Cache policy:** Not built: the news collector (M9) keeps ETag/Last-Modified and first-seen times.
**Point-in-time concerns:** `first_seen_at`/`ingested_at` required
arguments.
**Health check:** `FedRssNewsProvider.health()` — the monetary-policy feed, one request, no retry. Live: UP on 2026-11-03 (15 items; newest the 2026-10-28 FOMC statement).
**Tests:** `apps/api/tests/unit/providers/fedrss/`
**Official documentation URLs:** `federalreserve.gov/feeds/feeds.htm`
**Last verified date:** 2026-09-13
