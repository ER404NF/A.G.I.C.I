# SEC EDGAR

**Purpose:** US public-company filings, structured fundamentals (XBRL),
ticker/CIK mapping, and near-real-time filing discovery.
**Cost:** Free, no API key.
**Rights/usage limitations:** Fair-access rules (declared User-Agent,
rate limit); public EDGAR content is free to access/reuse.
**Account creation:** None — only a declared User-Agent
(`SEC_USER_AGENT_APP_NAME`, `SEC_USER_AGENT_CONTACT_EMAIL`).
**Authentication:** `User-Agent: <app name> <contact email>` header.
**Base URLs:** `https://www.sec.gov`, `https://data.sec.gov`.
**Example request:** `GET https://data.sec.gov/submissions/CIK0000320193.json`
**Example response location:** `apps/api/tests/fixtures/data/sec/`
**Rate limits:** 10 req/sec published; adapter self-limits to 8/sec
(`providers/sec/fair_access.py`).
**Coverage:** All SEC-registered filers; filings, XBRL facts, fund
datasets, near-real-time filing discovery feed.
**Known gaps:** `rss.py`'s discovery feed carries no reporting-period
info (`period_end` uses the filed date as a placeholder).
**Canonical mapping:** `providers/sec/mapper.py` → `Filing`/
`FundamentalFact`, `source="sec_edgar"`/`"sec_edgar_rss"`/`"sec_companyfacts"`.
**Retry policy:** Wired through `data_sources/http.py` (`ProviderHttp`) with the SEC policy: a 5xx is retried on the M0.39 schedule; a 429 or 403 is returned at once and never retried ("do not hammer SEC").
**Cache policy:** `FileResponseCache` (`data_sources/cache.py`), opt-in per client. Filing documents (`/Archives/edgar/data/<cik>/<accession>/<document>`) are cached indefinitely; Company Facts for one hour; submissions, the ticker map, the discovery feed and directory listings are never served from disk. Each read verifies the stored SHA-256.
**Point-in-time concerns:** `Filing.first_observed_at` can never precede
`filed_at`/`accepted_at` — enforced by the canonical model itself.
**Health check:** `SecEdgarProvider.health()` — Apple's submissions, one request with the declared User-Agent, no retry. Tested against a mock transport only: the SEC is not requested while the contact-address question is open (OWNER-ACTIONS #1).
**Tests:** `apps/api/tests/unit/providers/sec/`
**Official documentation URLs:**
`sec.gov/os/webmaster-faq`,
`sec.gov/search-filings/edgar-application-programming-interfaces`,
`sec.gov/files/company_tickers.json`, `sec.gov/files/company_tickers_mf.json`
**Last verified date:** 2026-09-13
