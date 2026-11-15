# M3 acceptance-test inventory (M3.30) - status per test intention

Source: `spec/milestones/M03.md` M3.30 (130 test intentions). Legend: **PASS** = verified by a run in
this environment; **PASS\*** = verified with the stated caveat; **PARTIAL** = part of it exists;
**OPEN** = not built. Environment: Windows 11, PostgreSQL 18, Chromium (Playwright) against a real API
and a seeded throwaway database. Nothing is committed and CI has run none of this. **No live source
was ever contacted**: every fetch test uses a mock transport, and no URL in
`config/instrument_master.yaml` has been verified against the live source.

**Totals: 128 PASS/PASS\*, 0 PARTIAL, 2 OPEN.** The OPEN items are exactly the sources that were not
built (Nasdaq funds, Alpaca mapping): their file formats/credentials are not available to verify.

Suites at the last full run: backend 1047 passed + 3 live-source tests skipped (need
`RUN_LIVE_SOURCE_TESTS=1`); web Vitest 321 passed; Chromium 51 passed (+24 opt-in visual);
ruff, mypy, `tsc -b`, eslint, `vite build` clean.

## Source ingestion (001-035)

| # | Status | Evidence |
|---|---|---|
| 001-002 ISO MIC fixture / bad header | PASS | `parsers/iso_mic.py` + `venue_registry.py` (`test_iso_mic.py`, `test_iso_mic_postgres.py`): venues created/enriched with own UUIDs, EXPIRED -> INACTIVE, bad header REJECTED; CSV header follows the registry layout as documented by the project, never checked against the live file |
| 003 Nasdaq listed current format parses | PASS | `test_parsers.py` |
| 004 footer timestamp extracted, not an instrument | PASS | `test_parsers.py::test_footer_is_metadata_not_a_security` |
| 005 blank/invalid symbol rejected | PASS | parser counts it unparsable + warning; more than 5% rejects the snapshot |
| 006 test issue stored, hidden from normal search | PASS | `TEST_ISSUE` staging + `include_test` default false (golden `test` group, route test) |
| 007 ETF flag classifies ETF | PASS | `test_classification.py` |
| 008 warrant name is not common equity | PASS | `test_classification.py` |
| 009 ACT/CQS/Nasdaq aliases all stored | PASS | `test_other_listed_act_cqs_and_nasdaq_symbols_are_all_stored_as_aliases` |
| 010 exchange code -> MIC via config | PASS | `config/instrument_master.yaml` + drift test; unmapped code = warning, never guessed |
| 011 SEC JSON parses | PASS | `test_parsers.py` |
| 012 CIK normalizes to 10 digits | PASS | `test_parsers.py` |
| 013 SEC issuer mapping does not duplicate a security | PASS | `sec_enrichment.py`; BRK-A/B share one issuer, two instruments (`test_sec_enrichment_postgres.py`, `test_sec_enrichment_plan.py`); exchange->MIC map is a project mapping, unverified against live data |
| 014 no SEC mapping does not drop a listing | PASS | unmatched SEC rows are counted, unmatched listings stay ACTIVE without a CIK (integration test) |
| 015 Alpaca credentials absent does not fail bootstrap | PASS\* | no Alpaca enrichment exists to fail |
| 016 Alpaca mapping stays provider-specific | PASS\* | since 2026-11-06 (CLOSEOUT 03-02, ADR-0088) `instrument-master alpaca-assets` writes Alpaca's own id / symbol / exchange / status / tradable / flags into `provider_instruments` beside the instrument and never touches the instrument, its symbol or its aliases (`test_alpaca_mapping_postgres.py` reads the instrument back unchanged); built from Alpaca's documentation and tested on documented-shape bodies, never run against Alpaca (OWNER-ACTIONS 2) |
| 017-018 Coinbase fixture / USD vs USDT | PASS\* | `parsers/reference.py` + `reference_reconcile.py` (`test_reference_sources.py`, `test_reference_sources_postgres.py`): BTC-USD/-USDC/-USDT are three instruments on a provider venue (no MIC), COINBASE_PRODUCT_ID identifier, provider mapping; the response field names follow the public docs as understood, never checked against the live API |
| 019-020 ECB pairs / not tradable | PASS\* | euro-based `FX_REFERENCE_PAIR` only (no crosses), provider mapping `tradable=false`; the `serieskeysonly` CSV columns are as the project understood them, unverified live |
| 021-022 Treasury CUSIP / reopening | PASS\* | CUSIP identifier, reopenings collapse to one instrument (latest auction description), TIPS/FRN from the security's own flags, past maturity -> MATURED; Fiscal Data field names unverified live, only the newest 10000 auction rows are requested |
| 023 KAP HTML keeps Turkish Unicode | PASS | `test_kap.py` |
| 024 KAP normalized CSV parses | PASS | `test_kap.py` |
| 025 KAP malformed/error page fails safely | PASS | `test_kap.py` (8 malformed bodies), integration rejection |
| 026 KAP count collapse triggers the gate | PASS | `test_kap.py`, `test_kap_import_postgres.py` (100 -> 40 rejected) |
| 027 Nasdaq funds disabled in disallowed mode | PASS* | `nasdaq_mfunds` is in `config/instrument_master.yaml` with `allowed_deployment_modes: [LOCAL_PERSONAL]`; `refresh_sources(..., deployment_mode='PUBLIC')` answers `DISABLED_IN_MODE` and makes no request (`test_a_source_not_allowed_in_the_deployment_mode_is_refused_without_a_request`, real PostgreSQL; break-checked 4/4); in the allowed mode it answers a recorded FAILED that says no parser exists and why, and downloads nothing (`test_a_source_with_no_parser_is_a_recorded_failure_and_downloads_nothing`; break-checked 2/2; also run live through `instrument-master --json refresh --source nasdaq_mfunds`). **The file itself is not published** (re-tested 2026-11-03: HTTPS answers 302 to the site's 404 page, FTP 550, and the FTP directory listing has no `mfundslist.txt`, although Nasdaq's SymbolDirDefs page still documents it), so no parser is written: the header would be a guess. |
| 028 SHA-256 recorded | PASS | `test_anomaly_and_store.py`, import tests |
| 029 identical bytes do not duplicate rows | PASS | `test_instrument_import_postgres.py::test_same_bytes_are_idempotent` |
| 030 parser id/version recorded | PASS | snapshot rows + build id inputs |
| 031 HTTP 200 error HTML rejected | PASS | `test_http_fetch_and_config.py`, `test_instrument_refresh_postgres.py` |
| 032 temporary outage retains last-known-good | PASS | `test_one_failing_source_does_not_block_or_roll_back_another` |
| 033 first missing snapshot does not delete | PASS | `test_instrument_disappearance_postgres.py` |
| 034 ETag/Last-Modified stored | PASS | refresh tests (validators stored and re-sent, 304 handled) |
| 035 raw path follows the hierarchy | PASS | `test_store_writes_raw_bytes_and_manifest` |

## Identity and reconciliation (036-055)

| # | Status | Evidence |
|---|---|---|
| 036 ticker is not a primary key | PASS | `test_instrument_schema_postgres.py` (two instruments share a symbol) |
| 037 same symbol on two markets = two UUIDs | PASS | planner + golden `DUP` |
| 038 one issuer -> many instruments | PASS\* | schema (issuer links) + import-resolution tests (Berkshire A/B); enrichment that creates them is OPEN |
| 039 one instrument, many provider mappings | PASS\* | schema uniqueness tests, and the Alpaca mapping adds its row beside another provider's for the same instrument (`test_two_mappings_for_one_instrument_are_allowed`); an asset id already mapped elsewhere is a reported conflict, not a relink |
| 040 confirmed symbol change keeps the UUID | PASS | `test_approving_a_symbol_change_keeps_the_survivor_uuid` |
| 041 former alias `valid_to` closes | PASS | same test (`FORMER_SYMBOL`, `valid_to`) |
| 042 ticker reuse by an unrelated issuer = new UUID | PASS | planner + `test_a_reused_ticker_by_an_unrelated_issuer_gets_a_new_uuid` |
| 043 provider deactivation does not delete | PASS\* | no deletion path exists; availability is a separate status |
| 044 delisted stays retrievable | PASS | details/resolver tests (INACTIVE/DELISTED still resolve with a warning) |
| 045 unknown type stays UNKNOWN | PASS | `test_classification.py` |
| 046 raw source name preserved | PASS | staging `raw_record`; Turkish names stored exactly |
| 047 name-only similarity never merges | PASS | planner tests (candidate only, `auto_merge: false`) |
| 048 candidate stores evidence | PASS | reconcile tests |
| 049 approval writes an audit event | PASS | `test_candidate_approval_and_rejection_write_audit_events` |
| 050 rejected candidate stays traceable | PASS | same test (status, `reviewed_at`, audit event) |
| 051 merged old id redirects | PASS | flow test + details API `redirected_from` |
| 052 build id changes with snapshot hash | PASS | `test_build_id.py`, flow test |
| 053 build id changes with parser/rules version | PASS | `test_build_id.py` |
| 054 same inputs -> same build id | PASS | `test_build_id.py` |
| 055 point-in-time alias lookup | PASS | `resolve_symbol(as_of=...)`, `test_point_in_time_lookup_returns_the_historical_symbol_owner` |

## Search (056-085)

| # | Status | Evidence |
|---|---|---|
| 056-057 exact ticker top-1, case-insensitive | PASS | golden set (100% gate) |
| 058 current listing alias ranks strongly | PASS | ranking ladder unit test + golden `BRK` aliases |
| 059 symbol prefix | PASS | golden `prefix` group |
| 060 exact company name | PASS | ranking ladder (`NAME_EXACT` 800) + golden `name` group |
| 061 typo fuzzy | PASS | golden `misspelling` group (word similarity) |
| 062-063 Turkish diacritics, dotted/dotless I | PASS | `test_normalization.py`, golden `turkish` group (100%), KAP integration |
| 064 BRK punctuation variants | PASS | golden `punctuation` group (100%) |
| 065-066 BTCUSD / BTC/USD find BTC-USD | PASS | golden `crypto` group |
| 067 BTC/USDT does not resolve as BTC/USD | PASS | `test_crypto_quote_assets_stay_distinct` |
| 068 EURUSD finds EUR/USD | PASS | golden `fx` group |
| 069 exact Treasury CUSIP | PASS | golden `bond` group plus the Treasury importer's own CUSIP identifiers and resolution (`test_reference_sources_postgres.py`) |
| 070-071 inactive excluded / included on request | PASS | golden `inactive`, route test |
| 072 test securities excluded by default | PASS | golden `test` group (`include_test`) |
| 073-075 MIC / asset-class / country filters | PASS | `test_filters_and_limits`, route parsing tests |
| 076 ambiguous symbol = several labelled rows | PASS | golden `ambiguous`, browser E2E (two markets) |
| 077 deterministic tie ordering | PASS\* | `_order_key` (score, active, symbol, MIC, id); asserted through repeated golden runs, no dedicated permutation test |
| 078-079 hard limit / oversized query | PASS | `test_filters_and_limits` (100 cap), route 422 for > 200 chars |
| 080 SQL injection payload harmless | PASS | `test_hostile_queries_are_harmless` (8 payloads incl. NUL, wildcards) |
| 081 superseded query cannot overwrite a newer one | PASS | Vitest "a superseded query can never overwrite..." |
| 082 no price/change/P&L fields | PASS | route contract test (`FORBIDDEN`), response allowlists |
| 083 local search works offline | PASS | every search test runs with no network; search never calls a source |
| 084 golden exact top-1 | PASS | `test_golden_set_meets_the_quality_gates` |
| 085 100k/300k p95 target | PASS | `docs/evidence/M03-search-benchmark.md` (p50 17.7 ms, p95 51.4 ms; API-level p95 not measured) |

## Watchlists (086-115)

| # | Status | Evidence |
|---|---|---|
| 086 arbitrary Unicode names | PASS | `test_ordering_and_names.py` (emoji, ZWJ, Turkish), route tests |
| 087 duplicate normalized name rejected | PASS | service + HTTP; a rename-conflict 500 was found and fixed (SAVEPOINT bug) |
| 088 rename | PASS | service, HTTP, UI, browser journey |
| 089 archive hides from the active query | PASS | service + HTTP + UI |
| 090 restore | PASS | `test_archived_lists_can_be_restored_whole`, HTTP, UI ("Archived watchlists") |
| 091-093 add / repeated add idempotent / remove | PASS | service + HTTP (`already_present`, no version bump) |
| 094 remove absent item is repeatable | PASS\* | returns 204 both times; covered by the service (`False`) rather than a dedicated HTTP repeat test |
| 095-096 many lists / no same-list duplicate | PASS | service tests + unique constraint |
| 097-098 deterministic item / list order | PASS | ordering tests, reorder endpoints |
| 099-100 reorder bumps version / stale = conflict | PASS | service, HTTP 409 `WATCHLIST_VERSION_CONFLICT`, UI |
| 101 nonexistent instrument rejected | PASS | service + HTTP 404 |
| 102 delisted stays in the list | PASS | `test_inactive_instruments_stay_in_the_list_with_their_status` |
| 103 symbol change follows via UUID | PASS | same test (symbol follows canonical identity) |
| 104-105 user A cannot read/mutate B's list | PASS | two-user IDOR tests at service and HTTP level |
| 106-107 JSON identity / CSV formula protection | PASS | `test_portability.py`, HTTP + browser download |
| 108 dry-run performs no mutation | PASS | `test_dry_run_writes_nothing_and_apply_matches_the_dry_run` |
| 109-110 ambiguous / unresolved reported | PASS | import tests + UI report |
| 111 round trip preserves content | PASS | export -> import into another user, browser re-import no-op |
| 112 Home preview respects order | PASS\* | items are read in `sort_order`; mapping tests keep the API order |
| 113 sidebar empty vs error differ | PASS | Vitest "sidebar states" |
| 114 archive does not delete instruments | PASS | service + HTTP |
| 115 no market/P&L fields in the watchlist DTO | PASS | response models are allowlists; export/detail tests |

## Architecture, security, operations (116-130)

| # | Status | Evidence |
|---|---|---|
| 116-119 no direct SEC / Nasdaq / Alpaca / KAP fetch in frontend | PASS | `no-direct-source-access.test.ts` (per-source URL scan + only the API client may fetch) |
| 120 browser storage is not the watchlist authority | PASS | `no-web-storage.test.ts` (storage allowed in one preferences module only) |
| 121 provider secrets absent from search/detail | PASS | details tests (`secret-asset-id`, raw metadata never appear) |
| 122 KAP HTML never rendered raw | PASS | parsed as data only; nothing renders imported HTML; `test_kap.py` (script content ignored) |
| 123-124 source config has `last_verified` and rights/cost metadata | PASS | required fields in `config.py`; generated doc + contract test |
| 125 source health becomes stale on failed refresh | PASS | `source_health.py` + migration `a1c3e5f70004`: persisted HEALTHY/FAILED/BLOCKED/NEVER_SYNCED, STALE/DISABLED derived at read time; a failed or blocked refresh leaves instruments and search untouched (`test_source_health_postgres.py`); shown by `instrument-master status` (`source_health`) |
| 126 last-known-good stays online after a failed refresh | PASS | refresh tests (canonical data untouched) |
| 127 schema anomaly aborts reconciliation | PASS | rejected snapshots reconcile nothing (`test_rejected_snapshot_stops_the_pipeline`) |
| 128 projection rebuilds offline | PASS | `rebuild_index` tests, benchmark (100k rebuild) |
| 129 live smoke tests separately marked | PASS | `tests/live` + `live_source` marker, skipped unless `RUN_LIVE_SOURCE_TESTS=1` |
| 130 doctor reports readiness | PASS | `trading-platform doctor` (verified against the dev DB) |

## What M3 does NOT do yet (honest limits)

- **Sources not built:** Nasdaq funds and Alpaca asset mapping. The SEC issuer/CIK enrichment, ISO MIC
  registry, Coinbase, ECB and Treasury importers exist but were only exercised on synthetic files.
  CUSIP resolution is only exercised on seeded data.
- **Live behaviour unverified:** no real URL was fetched; the KAP saved-page layout is unverified; all
  `last_verified` values say `not verified`.
- `rebuild-from-snapshots` only runs into an EMPTY database (it refuses otherwise, so curated history is
  never overwritten); a manual DELISTED decision therefore does not survive a rebuild (it is recorded in
  the audit log and status events, which a rebuild does not replay).
- **Not measured:** API-level p95 (M3.11.10); `dry_run`/import throughput on large files.
- **Manual/CI items:** the manual accessibility pass, 200% zoom/high contrast, Linux visual baselines,
  and a first real CI run remain with a person. The frontend is organised under `pages/`, `services/`
  rather than the spec's `features/instruments` and `features/watchlists` directories.
- Nothing is committed.

## Foundation closeout (2026-11-03)

* 03-03: the six automated sources were checked against the real endpoints (rows 001-002, 017-022): ISO MIC 2889 records, Nasdaq listed 5614 rows, other-listed 7665 rows, Coinbase 927 products, ECB 44 series, Treasury 4478 auction rows, every one with 0 unparsable rows. Real headers, footers and small excerpts are now fixtures (`tests/fixtures/data/instrument_master`, `tests/unit/instruments/test_live_excerpt_fixtures.py`, 6 tests), and `config/instrument_master.yaml` `last_verified` says so for those six. The earlier caveats 'never checked against the live source' in rows 001-002, 017-022 are superseded by this.
* 03-01 / row 027: see that row: the mode gate is built, the Nasdaq funds file is not published.
* 03-04: the SEC rows stay offline-only until OWNER-ACTIONS 1.
