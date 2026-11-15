# M4 Definition-of-Done gate (M4.1) - status per checkbox

Source: `spec/milestones/M04.md` M4.1 (43 checkboxes) and the test/quality items M4.136-M4.148.
Legend: **PASS** = verified by a run in this environment; **PASS\*** = verified with the stated
caveat; **PARTIAL** = part of it exists; **OPEN** = not built. Environment: Windows 11, PostgreSQL 18,
real Parquet/DuckDB, no network. Nothing is committed and CI has run none of this.

**M4 is NOT closed.** The provider-independent core (models, storage, streaming logic, browser
socket, service, policy, query API) is built and tested. As of 2026-10-09 a real Coinbase
WebSocket client (`CoinbaseWsTransport`, M4.19/M4.124) exists and has been live-verified against
the real public feed (see the Streaming and Test-items sections below), and as of 2026-10-10 the
ECB and US Treasury reference-data fetch job is real and live-verified too (see the Sources
section). Since 2026-11-05 an Alpaca REST adapter (`AlpacaMarketDataProvider`) and WebSocket transport
(`AlpacaWsTransport`) exist too (ADR-0081), built from Alpaca's own documentation and tested with mock
transports; **neither has ever been run against the real service**, because that needs the owner's keys
(OWNER-ACTIONS 2). Since 2026-11-06 the live pipeline runs continuously inside the API process
(`LiveMarketRuntime`, ADR-0082: single-owner lease, demand-driven connections, health at
`GET /api/v1/market-data/live-status`) and was run against the real Coinbase feed; a dropped stream's gaps are
repaired through REST (ADR-0084) and every provider caller draws from one PostgreSQL budget (ADR-0083).
The Alpaca limits in `providers/limits.py` were read from Alpaca's documentation on 2026-11-05 and Coinbase's
from Coinbase's (each entry's `provenance` says so); Yahoo's are still the spec's assumptions. "Works through
Alpaca" therefore stays PARTIAL; "works without credentials on Coinbase" is substantiated for both halves;
ECB/Treasury reference observations are fully real end to end.

**Totals (43 checkboxes, recounted directly row-by-row this tick after an earlier arithmetic slip
that had confused the separate M4.136-M4.148 test-items section with this one), recounted again on
2026-11-06 by a script that reads the five tables (Sources 8, Canonical data 11, Storage 7, Streaming 10,
Historical / backfill 7): 42 PASS/PASS\* (29 + 13), 1 PARTIAL, 0 OPEN.** The one PARTIAL is "U.S. equities/ETFs
work through Alpaca Basic IEX": everything is built and tested on documented-shape mocks, and what is missing
is the first real call with the owner's keys (OWNER-ACTIONS 2). Backfill (bars) was proven against the real Coinbase REST on 2026-11-03 (see the Backfill row); it had rested on a scripted fake provider, not a real
one — but Coinbase's live WebSocket and the ECB/Treasury reference-data fetch have both now been
proven against the real, live sources.

Suites at the last full run: backend 1847 passed + 6 live tests skipped by default
(`RUN_LIVE_SOURCE_TESTS`, `RUN_LIVE_MARKET_SOURCE_TESTS`) — the Coinbase WS smoke test passes for
real when `RUN_LIVE_MARKET_SOURCE_TESTS=1` is set (not part of the default/CI run); ruff (check +
format), `mypy src`, `alembic check` + downgrade/upgrade round trip, OpenAPI drift check clean; web
Vitest 902 passed, `tsc -b` and eslint clean (web suite count reflects M05-M07 work since this
gate's own milestone; not re-touched this tick).

## Sources

| Checkbox | Status | Evidence / caveat |
|---|---|---|
| U.S. equities/ETFs work through Alpaca Basic IEX | PARTIAL | message DTOs + normalizer, policy, resolver, live manager, sink, service exist and are tested against synthetic fixtures; since 2026-11-05 the REST adapter (`alpaca_rest.py`: `GET /v2/stocks/bars`, `feed=iex`, paging, Decimal numbers, session from the stored calendar) and the WebSocket transport (`alpaca_ws_transport.py`: auth message, subscribe, documented error codes) exist, with 160 unit tests on documented-shape mocks (REST 89, WebSocket 71), 11 PostgreSQL tests of the backfill job with a stored calendar, and break-checks (REST 33 mutants: 3 missed on the first run, then caught once the tests were strengthened; WebSocket 39; registry 12; backfill job 10, 2 missed at first in the worker entry point and then covered; credential reader 5, 1 missed at first and then covered; none missed in the final runs). **No real Alpaca data has ever flowed**: the five live tests skip without keys (OWNER-ACTIONS 2), and intraday bars are stored `UNKNOWN` until `market-data calendar-refresh` has stored a calendar (04-12, also never run against Alpaca); bars from the Alpaca WebSocket carry session `UNKNOWN` by design (the raw stream is not assumed to be regular hours, `messages.py`), and a regular-hours chart reports how many bars it left out (`excluded_unknown_session`) instead of hiding them |
| Alpaca limitations machine-readable | PASS\* | `providers/limits.py` (`ALPACA_BASIC_IEX`: IEX-only, 30 symbols, history since 2016, 200 req/min, 15-minute restriction) exposed by `GET /market-data/sources` (`limits`); `SubscriptionBudget.app_max` 28 < 30 (`test_source_limits.py`). Since 2026-11-05 each value is read from Alpaca's documentation (plan table: 30 WebSocket symbols, 200 calls/min, latest 15 minutes withheld, history since 2016) and carries a `provenance` line saying so; none has been confirmed by calling Alpaca |
| BIST policy: official delayed/manual vs unofficial | PASS | `policy.py`: `borsa_istanbul_import` = `OFFICIAL_DELAYED_MANUAL`, `yahoo_yfinance` = `UNOFFICIAL_PERSONAL`, disabled by default (an imported file is served with the label it was stored with, `MANUAL_IMPORTED` unless the person declared it official: 04-10), local-only (`test_provider_contracts.py`). The BIST importer itself is not built |
| yfinance never labeled official | PASS | quality is a property of the rule, `UNOFFICIAL_PERSONAL`; freshness labels it DELAYED/UNOFFICIAL; `SOURCE_LIMITS.official` is false; PUBLIC deployment refuses it |
| Coinbase public REST/WS without credentials | PASS\* | no credential is required by the policy/resolver either way. WS: `CoinbaseWsTransport` (`websockets` 17, real `wss://ws-feed.exchange.coinbase.com`) is a real client, live-verified 2026-10-09 via `market-data stream-test` and `tests/live/test_live_market_sources.py::test_coinbase_ws_btc_usd_delivers_real_parsed_events` (`RUN_LIVE_MARKET_SOURCE_TESTS=1`): real trade/quote/heartbeat messages parsed with zero schema errors. REST candles (`CoinbaseExchangeProvider.fetch_bars`) was already a real `httpx` client, not a fake; it is unit-tested against a mocked transport and was not independently re-verified live this tick |
| ECB rates are reference observations, not FX quotes | PASS | `reference_series/observations` tables, `ecb` policy = `OFFICIAL_REFERENCE` with `REFERENCE_ANALYSIS` only (no price/chart purpose). `marketdata/reference_fetch.py` (2026-10-10) is a real fetch job: `HttpDirectoryFetcher` -> the real `GET .../data/EXR/D..EUR.SP00.A?format=csvdata` (the empty `CURRENCY` segment is a real SDMX wildcard for every published currency, confirmed live, not a hand-picked subset) -> the existing `parse_ecb_observations` -> `write_observations`. Live-verified end to end: `trading-platform reference-data refresh --source ecb` against the real endpoint persisted 29 real currency series / 232 observations into the real database, immediately servable through the existing `/api/v1/reference-data/series` API with no further change |
| Treasury rates are reference observations, not bond prices | PASS | same pipeline, the real `GET .../daily-treasury-rates.csv/{year}/all`; live-verified: 13 tenors x 195 trading days = 2535 real observations persisted and re-run confirmed idempotent (re-fetching unchanged values moves only `last_seen_at`, never duplicates) |
| Unsupported zero-budget markets explicitly unsupported | PASS | `UNSUPPORTED_ZERO_BUDGET` quality, `UNSUPPORTED_CHANNEL`/`NO_PROVIDER_MAPPING`/`SOURCE_NOT_CONFIGURED` rejections in the resolver and bus; a missing source is `source: null` with a reason, never a substitute |

## Canonical data

| Checkbox | Status | Evidence / caveat |
|---|---|---|
| Every row references M3 `instrument_id` | PASS | FK in PostgreSQL tables; `instrument_id` column in Parquet (UUID string) |
| Provider and feed explicit | PASS | on every model, table and Parquet row; partition keys |
| Quality/provenance explicit | PASS | `MarketDataQuality` on every row and every WebSocket envelope |
| Event / receive / normalization time separate | PASS | three int-ns clocks in `models.py` (validated) |
| Nanosecond time preserved exactly | PASS | int64 ns in Parquet, exact RFC 3339 parse, decimal STRINGS in JSON (> 2^53) |
| Raw and adjusted bars never collide | PASS | `adjustment_mode` is part of the key and of read/coverage filters |
| Late/revised bars supported | PASS | `revision` + `SETTLED_BY_POLICY` / `REVISED_AFTER_SETTLEMENT`, highest revision wins regardless of arrival order |
| Gaps are first-class records | PASS | `market_data_gaps` with reason/status; repeatable, never resets status |
| Locally derived bars labeled | PASS | `LIVE_AGGREGATED` / `DERIVED_LOCAL` origin |
| No silent forward-fill | PASS | aggregation skips partly covered buckets and reports them; missing is `null`, never 0 |
| Corporate-action adjustments never overwrite raw | PASS\* | the separation exists (`adjustment_mode` is part of every series key) and since 2026-11-06 (CLOSEOUT 04-06, ADR-0085) corporate actions are stored as the provider states them with `effective_date`, `first_seen_at`, `ingested_at` and an empty `provider_created_at` (Alpaca states none), and a split-adjusted series is DERIVED from RAW bars under `DERIVED_CUSTOM` (RAW is only read; a new split revises only the bars it changes; `--known-at` is point in time; tests on real PostgreSQL and Parquet read RAW back unchanged). Splits only: dividends, spin-offs and mergers are stored and listed as not applied. The Alpaca fetch has never run (OWNER-ACTIONS 2) |

## Storage

| Checkbox | Status | Evidence / caveat |
|---|---|---|
| PostgreSQL holds metadata/coverage/gaps/latest/runs/reference | PASS | migrations `a1c3e5f70005/6`, real-PostgreSQL tests |
| Parquet holds bulk bars and optional tick data | PASS | bars (built). Tick Parquet is optional by the box's own words (M4.1 "optional selected tick data") and M4.127 ("M4 keeps tick capture demand-driven; later microstructure research can opt in"): not built, by the spec |
| DuckDB reads historical Parquet | PASS | `read_bars` / `read_bars_table`, partition pruning |
| Manifests / hashes / schema versions | PASS | `market_data_files`, content-addressed names, SHA-256, `SCHEMA_VERSION` |
| Tiny files compacted | PASS | crash-safe `plan_compaction` + `market-data compact` (crash before/after commit tested) |
| Raw provider artifacts bounded retention | PASS\* | since 2026-11-06 (CLOSEOUT 04-08, ADR-0086) every REST answer a backfill parsed is kept compressed and content-addressed under `data/raw/market_data/` with a manifest row; the tree is capped (`MARKET_DATA_RAW_MAX_LOCAL_GB`, default 10, this project's number) and `market-data raw-artifacts --prune` deletes the oldest artifacts only while over the cap and only when canonical bars cover the window and the file still matches its hash. The WebSocket trade/quote journals of M4.62 are not kept (optional tick capture, M4.127); the real Coinbase and Alpaca answers have not been put through it yet (Coinbase: next live backfill) |
| `fsck` detects corrupt/missing/orphan | PASS | `market-data fsck` (MISSING, UNREGISTERED, HASH_MISMATCH, SCHEMA_MISMATCH, CORRUPT, TEMP_LEFTOVER) |

## Streaming

| Checkbox | Status | Evidence / caveat |
|---|---|---|
| Central subscription budget | PASS | `SubscriptionBudget` |
| Active chart highest priority | PASS | P0-P4 priority, 40-symbol test keeps the chart |
| Alpaca Basic limit cannot be exceeded | PASS\* | app ceiling 28 of 30; enforced in the budget and tested with a fake socket; never against Alpaca |
| Saved watchlists do not imply all symbols stream | PASS | SAVED != STREAMED, `snapshot_only` overflow |
| Disconnects trigger reconnect + reconciliation | PASS\* | reconnect/backoff/resubscribe and the persisted `WS_DISCONNECT` gap exist, and since 2026-11-06 the gap is repaired: the live runtime's scanner queues `market_data.gap_repair`, which fetches the window through REST with the shared budget and closes the gap only on stored evidence (`RESOLVED` / `UNRESOLVABLE` / `WAITING_PROVIDER_WINDOW`, never fabricated; CLOSEOUT 04-04, ADR-0084). Run against the real Coinbase REST on 2026-11-06 (20 bars for a 20-minute window, real `SEQUENCE_GAP` rows repaired). Alpaca's withheld-window path has run on mocks only |
| Coinbase sequence gaps detected | PASS | ADR-0089 (2026-11-06): the first live check (2026-10-09) saw the product's sequence also advance on order-book events this build never subscribes to, and the build accepted "a gap on nearly every message" as Coinbase's behaviour. Watching the real feed on a 1m chart showed what that cost (525 gaps in 436 events, real matches discarded as out of order, false open gaps and a false "Data gap" banner), so matches are now tracked by `trade_id` (contiguous per product), tickers by their own sequence for ordering only, heartbeats as liveness. `tests/unit/marketdata/test_coinbase_tracking.py` (13 tests) and `test_live_manager.py` 'a sequence gap is reported open and the stream continues'; real feed, 80 s: 956 messages, 876 events, 0 gaps, 0 duplicates |
| Alpaca `updatedBars` revise prior bars | PASS | revision + 1 of the same logical bar (fixture-based) |
| Corrections/cancel-errors handled | PASS | canonical linked trade + exact minute rebuild |
| Queues bounded | PASS | per-client outbox, sink writer buffer (loss counted + gap raised), lag close 1013 |
| Slow browser cannot block ingestion | PASS | nothing in `on_events` awaits; lagging client is closed, others lose nothing |

## Historical / backfill

| Checkbox | Status | Evidence / caveat |
|---|---|---|
| Backfill demand-driven | PASS\* | `marketdata/backfill.py` + `POST /market-data/backfills`: a range is planned against stored coverage and open gaps and only the missing part is fetched; a rerun of a covered range requests nothing (`test_marketdata_backfill_postgres.py`). Executed against a scripted fake provider AND, since 2026-11-03, against the real Coinbase Exchange public REST (no key): `market-data backfill --execute` for BTC-USDT, 1h, 2026-11-01T04:00Z..2026-11-03T04:00Z wrote 45 bars in 1 chunk; `fsck` ok; a rerun's dry-run estimated 0 provider requests; the bars served by `GET /api/v1/market-data/bars` (source `coinbase_exchange` / `public_rest` / `EXCHANGE_PUBLIC_LIVE`) match the provider's own candles for the same window exactly on open, high, low, close and volume (45 of 45). BTC-USDC returned an empty list from the provider for that window (0 bars written, said so, no error). |
| Missing coverage creates idempotent backfill job | PASS\* | `market_data.backfill` job (retry-safe) enqueued once per (all semantic fields + missing work); repeat = same job, a failed job does not block a retry, overlapping requests coalesce only within one series (`test_market_data_backfill_routes.py`, `test_backfill_planning.py`). The queue worker never ran it with a real adapter |
| Provider rate limits centrally respected | PASS\* | one budget per provider kept in PostgreSQL (`shared_ratelimit.py`, ADR-0083; priorities P0-P3 as reserves, a 429 blocks every caller, every attempt including retries draws a token, 90% of the recorded limit); the backfill job, `backfill --execute`, gap repair and queued repairs all draw from it (CLOSEOUT 04-05). The Alpaca limit itself (200 a minute) is from its documentation and has never been exercised against Alpaca |
| Coinbase 300-candle windows | PASS\* | the executor splits a range by the source declared per-request limit (700 bars at 300 -> 300/300/100, tested); `CoinbaseExchangeProvider` splits a range into windows of at most 300 candles (`test_coinbase_exchange.py`) and the 2026-11-03 live backfill used it |
| Coinbase absent buckets not synthesized | PASS\* | aggregation/gap logic never invents bars, and `CoinbaseExchangeProvider` never fills an absent bucket (`test_a_bucket_with_no_trades_is_absent_not_a_fake_zero_candle`); in the 2026-11-03 live backfill the provider returned 45 candles for 48 hourly buckets and exactly those 45 were stored |
| yfinance 60-day intraday constraint enforced | PASS\* | `clamp_to_provider` cuts intraday requests to 60 days (daily unaffected) inside every backfill plan; no yfinance adapter exists |
| Source-quality metadata through backtesting lineage | PASS* | M4's part is done: quality is stored on every bar and in `market_data_build_id`. The binding itself belongs to the backtest (M4.134 "Later backtest must bind: instrument_master_build_id, market_data_build_id, provider/feed, source quality, session policy, adjustment mode, gap policy"); M13 is the backtesting milestone (`spec/milestones/M13.md`), so there is nothing to build here until then |

## Test and quality items (M4.136-M4.148)

| Item | Status | Evidence / caveat |
|---|---|---|
| Fixtures (M4.136) | PASS\* | `tests/fixtures/market_data/` - SYNTHETIC, documented in its README; none captured from a provider |
| WebSocket simulator (M4.137-4.140) | PASS | `tests/fakes/fake_market_ws.py` with the spec's scenarios |
| Critical Alpaca/Coinbase tests (M4.138-4.139) | PASS\* | normalizer/manager tests on fixtures; the Alpaca REST adapter and WebSocket transport are tested on documented-shape mocks (`test_alpaca_rest.py`, `test_alpaca_ws_transport.py`, including a scripted login through `LiveManager`) |
| Subscription-limit test (M4.140) | PASS | 40 symbols -> provider receives <= cap |
| Storage tests (M4.141) | PASS | atomic write, idempotent retry, compaction, fsck, real PostgreSQL manifests |
| Fault injection (M4.142) | PASS | disk full on bar write, DB hiccup on latest write, lost lease, crash mid-compaction, silent stream |
| Live smoke suite (M4.143) | PASS\* | `coinbase_ws_btc_usd` now connects to the real exchange and asserts real messages parsed cleanly (`RUN_LIVE_MARKET_SOURCE_TESTS=1`, 2026-10-09); the five Alpaca cases (REST health and daily AAPL bars, the market calendar, an IEX login, the always-on `/v2/test` stream, Apple's 2020 split from the corporate-actions endpoint) skip and say why until the owner's keys exist (OWNER-ACTIONS 2); the first four bodies were run once against stand-ins for the network to catch typos, which proves nothing about Alpaca, and the fifth has not been run at all |
| Performance targets (M4.144) | PASS\* | `scripts/bench_market_data.py` (reads/normalizer/fan-out) + `scripts/bench_latest_api.py` (latest-state API, real PostgreSQL), this machine: see below. 4 of 5 targets met outright; the latest-API target initially missed at 200 instruments (the API's own max batch), then was fixed and re-measured the same day — all 5 now met |
| Disk/memory targets (M4.145) | PASS\* | 3 of 5 already held elsewhere: no full dataset in RAM (Parquet/DuckDB streaming reads), bounded queues (Streaming section, PASS), finite chart windows (M5). The other two were built 2026-10-18 in `marketdata/disk.py`: the cap is an APP-LEVEL quota on the Parquet tree (`Settings.market_data_max_local_gb` / `MARKET_DATA_MAX_LOCAL_GB`, default 50 = the spec's own example `storage.max_local_gb`; the spec says exact thresholds are configurable), not raw filesystem capacity. `market-data doctor` gains a `disk_cap` check: `ok` below 85%, `WARNING` from 85% (exit stays 0), `FAILED` at 100% (exit 1). `run_backfill(disk_guard=...)` asks before EVERY provider request and, once the cap is reached, stops there with `paused_reason` set (stored bars kept, no coverage claimed for the rest, a rerun resumes) - wired into both the queue job handler and `backfill --execute`. Live-verified with a scratch data root: 0.90 GiB of a 1 GiB cap -> `WARNING: ... (90.0%)` exit 0; 1.10 GiB -> `FAILED: ... (110.0%)` exit 1. CAVEAT: "pause before exhaustion" is read as 100% of the configured cap (the spec gives no second number); a filesystem-free-space floor is not implemented |
| Security controls (M4.146) | PASS\* | owner-only routes, browser can never name a provider/URL, credentials only as booleans, error redaction (bearer/header/token), no order endpoints; no live-secret scan against real keys |
| Data-rights metadata (M4.147) | PASS\* | `SourceLimits.data_rights` per provider + the generated guide; every entry says the terms were NOT reviewed (personal local research only, no redistribution). No terms were read or verified |
| Generated source guide (M4.148) | PASS\* | `docs/generated/market-data-sources.md` rendered from policy + limits, drift-checked by `tests/contract/test_market_data_sources_doc.py`; it states nothing was verified live |
| Runbooks | PASS* | the eight files M4.149 names exist since 2026-11-03 (`market-data-backfill`, `-live-reconnect`, `-gap-repair`, `-compaction`, `-fsck`, `bist-manual-data-import`, `yfinance-personal-source`, `reference-data-refresh`) beside the overview `market-data.md`; each says plainly what does not exist yet (BIST bars importer). Commands were run against the real e2e database; the live-reconnect text rests on tests and the 2026-10-09 smoke run |

### Performance run (2026-09-22, this machine)

| Target | Measured | Verdict |
|---|---|---|
| Read 10k bars p95 <= 250 ms | 41 ms columnar (Arrow) / 205 ms as `MarketBar` objects | met both ways |
| Read 100k bars p95 <= 750 ms | 80 ms columnar / **2,062 ms as objects** | met only columnar; object path misses. Cost is per-row validated dataclass construction; bulk consumers must use `HistoricalBarStore.read_bars_table`. The HTTP API caps a response far below 100k bars |
| Normalizer >= 10k events/s | ~104k events/s | met |
| Browser fan-out enqueue p95 <= 20 ms | 0.11 ms with 200 subscribed clients | met |
| Latest API p95 <= 100 ms | **measured 2026-10-11, before fix**: 1 instrument 5.9 ms, 50 instruments 86.8 ms, 200 instruments (the API's own max batch) 338.9 ms. **After batching the same day**: 1 instrument 6.2 ms, 50 instruments 8.3 ms, 200 instruments **29.3 ms** | met at every size after the fix |

Measured by the new `scripts/bench_latest_api.py` (real PostgreSQL, throwaway schema, real
`MarketDataQueryService.get_latest`, not a mock) — unlike the other four targets above, this one
needs a live database, so it is a separate script from `bench_market_data.py`. Root cause of the
200-instrument miss: `get_latest` resolved context/lineage and read quote/trade/bar for EACH
instrument in a plain sequential Python loop (roughly 5 queries x N instruments, not batched) — a
real, quantified scaling gap, not a regression. **Fixed the same day**: `query_service.py`'s
`get_latest` now does one `WHERE instrument_id IN (...)` query for every instrument's row (new
`_context_batch`), one `DISTINCT ON (instrument_id)` query per table per distinct resolved
provider for the newest quote/trade/bar (new `_newest_batch`, replacing the now-dead per-instrument
`_newest`), and loads the session calendar at most once per (instrument type, MIC) pair instead of
once per instrument. Covered by 3 new integration tests in
`tests/integration/test_marketdata_query_postgres.py` targeting exactly the failure modes a batch
rewrite risks — same-provider instruments never cross-contaminate each other's newest row, the
first missing instrument (in request order, matching the old per-instrument behavior exactly) is
the one the 404 names, and the calendar is loaded once for several equities sharing one — each
checked to fail first by deliberately reintroducing the corresponding bug, confirmed, then
restored. All 21 pre-existing `get_latest`/`market_data` route tests still pass unchanged. Full
backend suite: 1862 passed, ruff/`mypy src` clean.

## What is still open (ordered by what unblocks the most)

1. Alpaca: the REST adapter and WebSocket transport are built (2026-11-05, ADR-0081) from Alpaca's
   documentation and tested with mock transports. Open: the first live verification of every URL, field and
   limit (needs the owner's keys, OWNER-ACTIONS 2); the calendar fetch that gives intraday bars their
   session is built (`market-data calendar-refresh`, 04-12) and equally unrun. Coinbase's WebSocket half is done and live-verified (2026-10-09, `CoinbaseWsTransport`)
   and its REST candle fetch was proven live on 2026-11-03 (the Backfill section).
2. DONE 2026-11-06 (04-03): the process entrypoint exists; `LiveMarketRuntime` is started by the API lifespan and
   what drives `SubscriptionBudget.want(...)` is the browser socket's own subscriptions (the bus's refcount).
3. Backfill: the shared rate budget is DONE (04-05) and gap repair is DONE (04-04). The BIST manual
   importer for the project's own `ohlcv_v1` layout is DONE (04-10, ADR-0087). `yfinance` (and its `pandas`
   dependency) was explicitly scoped OUT as a project dependency in an earlier pass (M1.5.1,
   `data_sources/providers/yfinance_research/__init__.py`'s own docstring); the BIST BULLETIN
   importer's own spec rule (M4.27) says "never guess undocumented direct download patterns...
   parse only after actual file schema is inspected/versioned" — no real bulletin file has ever
   been obtained, so there is nothing yet to inspect and a parser would be guessing, which the spec
   itself forbids.
4. Corporate actions are DONE (04-06) except the first live fetch. (The Alpaca calendar fetch into `market_sessions` is built, 04-12, never run against Alpaca.) (Reference-data fetch for ECB
   and US Treasury is DONE and live-verified, 2026-10-10 — see the Sources section.)
5. A repair path for `fsck` MISSING files: the spec only requires detecting them (M4.65), but the
   runbook's "backfill again" cannot work because the planner trusts coverage rows that still claim
   the lost range (found 2026-10-18; the e2e data root under `%TEMP%` lost 31 of 37 Parquet files
   while coverage still said January-October). Needs a decision, since withdrawing coverage is a
   destructive database change the spec does not describe. Trade/quote Parquet, raw-artifact
   retention, a filesystem-free-space floor next to the quota.
   (`get_latest`'s query scaling gap is DONE and re-measured, 2026-10-11; the M4.145 disk cap
   warning + backfill pause is DONE, 2026-10-18 - see the Test-items table.)
6. Wire the frontend hooks (built and unit-tested: `MarketSocket`, `useMarketBars`, `decimalToChartNumber`) into a page and exercise them against the real socket in a browser (M5); the remaining CLI commands (`repair-gaps`, `source-health`, `import-bist-bulletin`) — `stream-test` and `reference-data refresh` are both done.
