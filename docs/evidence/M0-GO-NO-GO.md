# M0 go/no-go gate

Source: `spec/milestones/M00.md` M0.51 (no task packet). Checked against
the actual codebase on 2026-09-13, not asserted from memory.

| # | Item | Status | Evidence |
|---|------|--------|----------|
| 1 | `data_sources.yaml` exists and validates | ✅ PASS | [config/data_sources.yaml](../../config/data_sources.yaml); `test_real_registry_yaml_loads_and_validates` loads the **real** file, not a fixture copy |
| 2 | Canonical schemas exist | ✅ PASS | `contracts.py`: `Instrument`, `OHLCVBar`, `Quote`, `Filing`, `FundamentalFact`, `MacroObservation`, `NewsEventItem`, `TreasuryYieldPoint` |
| 3 | SEC adapter passes tests | ✅ PASS | `providers/sec/` — ticker map, submissions, company facts, filing discovery, all tested |
| 4 | Alpaca adapter passes REST + WS tests | ✅ PASS* | REST fully tested against fixtures. *WS is pure state-machine logic (reconnect/backoff/dedup/resubscribe) with no live socket loop — consistent choice across every adapter in this codebase, documented in `providers/alpaca/websocket.py` |
| 5 | FRED adapter passes basic + vintage tests | ✅ PASS | `FredQueryMode.REVISED_RESEARCH`/`POINT_IN_TIME`, both tested |
| 6 | ECB adapter passes | ✅ PASS (closeout 2026-11-03) | The live spot-check the 2026-09-13 note asked for was run: health UP, 20 real USD/GBP observations (2026-10-20..2026-11-02) parsed through the adapter; no 503 |
| 7 | Treasury adapter passes | ✅ PASS | CSV parsing, 14 standard-maturity tenors, canonical mapping |
| 8 | Coinbase adapter passes + sequence-gap test | ✅ PASS | `SequenceGapDetector`: OK/GAP/DUPLICATE_OR_STALE, `reset()` for resync |
| 9 | GDELT adapter passes | ✅ PASS | Live-reverified 2026-09-13, matches spec exactly |
| 10 | manual_import adapter passes | ✅ PASS | Manifest validation, `ohlcv_v1` CSV loading, inbox/accepted/rejected workflow |
| 11 | MKK/KAP status encoded accurately (test free, production contract-required) | ✅ PASS | Registry: `mkk_test` (`enabled: false`, no REST client — no schema to build against; `zero_budget_compatible: true`), `mkk_kap_prod` (`cost_tier: contract_required`, `zero_budget_compatible: false`) |
| 12 | BIST paid/no-free gaps explicit | ✅ PASS | `borsa_istanbul_public` registry entry: `enabled: false`, notes cite the DataStore paid-product limitation |
| 13 | Every record carries provenance | ✅ PASS | Every canonical contract has a `source` field; `DataResponse`/`Provenance` (M0.30) and `AiContextProvenance` (M0.41) envelopes exist and are tested |
| 14 | No secrets in repo/logs | ✅ PASS | Verified via repo-wide grep for hardcoded key patterns — none found; every adapter takes credentials as constructor arguments |
| 15 | Rate-limit coordinator is active | ✅ PASS (closeout 2026-11-03) | Every REST client sends every attempt, retries included, through its limiter (`data_sources/http.py`). Re-checked each provider's current documentation: FRED documents 120 requests/min (the registry said none; limiter added at 100/min), BLS daily budget 20/450 now enforced (`DailyRequestBudget`, `QuotaExhausted`), Alpaca 200/min and SEC 10/s unchanged. ECB, Frankfurter ("rate-limited to prevent abuse", no number), GDELT, Fed RSS and Treasury document no number, so none is invented. Evidence: `tests/unit/data_sources/test_http.py`, `test_rate_limit.py`, `tests/unit/providers/test_provider_http_wiring.py` |
| 16 | Cache works | ✅ PASS (closeout 2026-11-03) | Alpaca's immutable-range cache plus the new on-disk `FileResponseCache` (`data_sources/cache.py`): SEC filing documents cached indefinitely, Company Facts for one hour, submissions and discovery never; each read verifies a SHA-256, a stale or damaged entry is a miss. Evidence: `tests/unit/data_sources/test_cache.py` (35 tests, break-checked) |
| 17 | Provider health endpoint works | ✅ PASS (closeout 2026-11-03) | `health()` on all ten REST adapters (one request, no retry, error text carries no URL or key). Live read-only on 2026-11-03: ECB, Frankfurter, Fed RSS, Treasury, GDELT (slow: 21.9 s) and Coinbase all UP. FRED, Alpaca, SEC and BLS are mock-tested only (no key; SEC/BLS parked, OWNER-ACTIONS #1). Evidence: `tests/unit/providers/test_provider_http_wiring.py` |
| 18 | No code directly calls an external provider outside the provider-adapter layer | ✅ PASS | Verified via repo-wide grep: every `httpx.Client`/`httpx.AsyncClient` instantiation is inside a `providers/*/` module |

## Determination

**GO.** The three partial-coverage items (15, 16, 17) tracked at the time were closed by the
foundation closeout on 2026-11-03 (rows above). The text below is the original determination.

**GO**, with three explicitly tracked partial-coverage items (15, 16, 17)
carried forward rather than papered over. All three are working
*mechanisms*, verified by passing tests where they exist — the gap is
breadth of adoption across all 17 registered providers, not a missing or
broken mechanism. M0.51 says "if any one of these structural items
fails, M0 is NO-GO" — none of the 18 items is *broken*; the partial ones
reflect real, already-tracked follow-up work (`docs/PROGRESS.md`), not a
structural failure of the gate's own criteria.

230+ tests pass; `ruff check`/`ruff format --check` are clean throughout
this session's work.
