# KAP (Kamuyu Aydınlatma Platformu) + MKK

**Purpose:** Turkish public company disclosures.
**Cost:** Free (public site); MKK API Portal test environment free;
production REST requires a paid/contracted agreement.
**Rights/usage limitations:** Public site — manual/low-volume use only,
no high-intensity crawling. Production REST requires a signed BIST
data-distribution agreement + MKK authorization + IP allowlisting.
**Account creation:** None for the public site. Free MKK API Portal
account for the test environment (`MKK_API_KEY`) — approval required.
**Authentication:** None (public site); HTTP Basic (MKK test gateway; the credential pair the portal issues is not documented in the specification - OWNER-ACTIONS #2f).
**Base URLs:** `https://www.kap.org.tr/` (public site, reference only); `https://apiportal.mkk.com.tr/` (portal); `https://apigwdev.mkk.com.tr/api/vyk` (test gateway REST).
**Example request:** `GET https://apigwdev.mkk.com.tr/api/vyk/disclosures?disclosureIndex=100` (the first 50 disclosures from that index) with `Authorization: Basic ...`.
**Example response location:** `apps/api/tests/fixtures/data/mkk/vyk_openapi_0.0.1.json` is the vendor's own OpenAPI document (real); the bodies in the tests are built from its schemas with invented values.
**Rate limits:** The portal's Free plan: "Throttling for 6 calls per min". The client limits itself to 5 and does not retry a 429.
**Coverage:** All eleven operations of the specification: members, memberSecurities, memberDetail, lastDisclosureIndex, funds, fundDetail, disclosures, disclosureDetail, downloadAttachment, caEventStatus, blockedDisclosures (`MkkRestClient`), plus a paging iterator over disclosures.
**Known gaps:** Never called: the portal account needs MKK's approval, so no real response has been read (the specification types each list endpoint's body as one item while describing a list; the client accepts either and validates strictly). No canonical `Filing` mapping yet: KAP disclosures become news items and events in M9. `kap_public` (the website) has no client by design (M0.24). `mkk_kap_prod` is `enabled: false`, `cost_tier: contract_required` - never mark it free-production-ready.
**Canonical mapping:** None in M0 (M9 maps disclosures to events).
**Retry policy:** Shared layer; 5xx on the M0.39 schedule, 401/403 never, a 429 returned as `MkkApiError` with `retry_after_seconds`.
**Cache policy:** None.
**Point-in-time concerns:** N/A.
**Health check:** `MkkRestClient.health()` -> `lastDisclosureIndex`, one call, no retry; the gateway's own message (never the credentials) is reported.
**Tests:** `apps/api/tests/unit/providers/kap/`,
`apps/api/tests/unit/providers/mkk/`
**Official documentation URLs:** `kap.org.tr`, `apiportal.mkk.com.tr` (product page `/products/6765bc408e6d51715bccf5a5/detail`), `apigwdev.mkk.com.tr/api/vyk?openapi`, `mkk.com.tr/haberler/mkk-api-portal-yayinda`.
**Last verified date:** 2026-11-03: the portal's public product page and the OpenAPI document were read and downloaded (no credentials, no API call). 2026-09-13: KAP public site confirmed live.