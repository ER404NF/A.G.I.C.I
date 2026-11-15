# Borsa İstanbul (public display data)

**Purpose:** Turkish equity/derivatives market reference display.
**Cost:** Free (public display page only).
**Rights/usage limitations:** 15-minute-delayed display, human reference
only — complete historical data is a paid DataStore product, not
zero-budget. No high-frequency scraper permitted.
**Account creation:** None.
**Authentication:** None.
**Base URLs:** `https://www.borsaistanbul.com/en/data` (reference only —
no HTTP client implemented, deliberately).
**Example request:** N/A.
**Example response location:** N/A.
**Rate limits:** N/A.
**Coverage:** N/A — reference URL and classification only.
**Known gaps:** No scraper/adapter exists (by design, per M0.23's
explicit prohibition on high-frequency scraping). `enabled: false` in
the registry.
**Canonical mapping:** N/A.
**Retry policy:** N/A.
**Cache policy:** N/A.
**Point-in-time concerns:** N/A.
**Health check:** N/A.
**Tests:** `apps/api/tests/unit/providers/bist/`
**Official documentation URLs:** `borsaistanbul.com/en/data`,
`borsaistanbul.com/en/data/equity-market-data`,
`borsaistanbul.com/en/data/derivatives-market-data`
**Last verified date:** 2026-11-03 - page read again: "All data are 15 min delayed" (the same statement as on 2026-09-13). Decision recorded (closeout 00-12): no client is built, because M0.23 says "do not build a high-frequency scraper against public pages" and to preserve the manual-import path; the page publishes charts and bulletins for people, not an API, and historical sets are sold through Borsa Istanbul's DataStore. The manual CSV provider (`providers/manual_import/`, M0.28) is the supported route.
