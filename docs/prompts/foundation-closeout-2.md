# Foundation closeout, pass 2: finish what pass 1 left open

You are the A.G.I.C.I. coding agent, continuing the run defined in `docs/prompts/foundation-closeout.md`.
Every rule in that file still applies (scope M00-M09, the banned-words rule, the verification set, the
definition of done). This file does not replace it. It says what pass 1 finished, what it left, and in what
order to finish the rest.

An independent re-check on 2026-11-05 confirmed pass 1's recorded numbers (backend suite green against
real PostgreSQL, `ruff`, `mypy src`, `alembic check`, `tsc -b`, eslint and Vitest clean) and found that
**45 of 102 register rows in `docs/evidence/CLOSEOUT.md` are still OPEN, plus about 300 OPEN gate rows**.
The foundation is not closed. Your job is to close it, not to add anything new.

## 0. Housekeeping first (small, do it before building)

1. Re-read `AGENTS.md`, `spec/CODING_ORDER.md`, `spec/SECURITY.md`, `docs/evidence/CLOSEOUT.md`,
   `docs/evidence/OWNER-ACTIONS.md` and the gate file of the milestone you are in.
2. Work in the main checkout `C:\Projects\AGICI`. The app is untracked in git, so a Claude worktree has no
   `apps/` and a hook blocks edits in the base checkout from there. If you find yourself in a worktree
   session, say so and stop that route; do not copy-and-junction your way around it.
3. `watchlist-flake-service.patch` and `watchlist-flake-specs.patch` sit in the repo root and in
   `.claude/worktrees/charming-northcutt-33fb59/`. Both patches are already applied. Delete the two root
   copies after confirming with `git apply --check -R` (or a diff) that the working tree contains them.
   Do not delete the worktree directory; list it in the final report for the owner.
4. The service patch (`apps/web/src/services/watchlists.service.ts`, narrower query invalidation) was
   recorded as not needed: the specs passed 5/5 full runs without it once they archived their own lists.
   Decide with evidence: revert it and run the watchlist e2e specs in 5 full runs; keep it only if a
   measured failure returns, and then say which one in the evidence. Unneeded product change is a cost.
5. Fix `docs/evidence/M05-gate.md` row 110: the test 'shows the latest value until the pointer is on a bar'
   is in `price-chart.test.tsx`, not `indicator-legend.test.tsx`. Then re-run the script that checks every
   quoted test title in all gate files exists, and fix any other mismatch.
6. One Vitest run failed 6 tests, and two reruns passed 1444/1444. Find it: run the web suite several times
   while the CPU is loaded (for example beside `mypy`), capture the names, and fix the root cause (a timing
   assumption, shared state, an unawaited effect). A flaky test is a failing test.
7. A flaky backend test: `tests/integration/test_fundamentals_api_postgres.py::
   test_ttm_as_of_before_a_restatement_never_uses_the_restated_quarter` failed once in a full run (it then
   passed 3 of 3 alone and with its whole file). It asserts `"462" not in json.dumps(early)`, and the
   response contains random UUIDs: one run's issuer id ended `...e34626ba`, which contains "462". Assert on
   the parsed values (the quarters and values in the points) instead of a substring of the whole body, then
   search every test for the same pattern (a short numeric or hex string checked with `in` / `not in`
   against serialized output that includes generated ids) and fix each one.
8. Confirm secrets are safe before anything is staged: `.env` and `secrets/*` ignored, no key in any file.
   You still do not commit or push unless the owner tells you to. The owner has been told nothing is
   committed; remind them in the final report.

## 1. The order of work, and why

Fix in dependency order. Each step unblocks the next, and a later step may not be marked done on a mock the
earlier step should have supplied.

### Step A. M04 market data (the chart, indicators and drawings all wait on it)

- **04-03 Always-on live market-data service** (M4.66-M4.67) beside the API: owns the Coinbase and Alpaca
  connections, graceful shutdown, health, never silently degrades, refcounted subscriptions, reconnect.
  Prove it for real with Coinbase (no key). Alpaca runs against the local fake server until the owner
  supplies keys.
- **04-04 Disconnect gap repair job** for `WS_DISCONNECT` gaps (record exists, nothing repairs it).
- **04-05 One shared rate-limit budget** across worker, API and live processes.
- **04-06 Corporate-action ingestion and adjusted-series builder**, never overwriting raw bars.
- **04-08 Raw provider artifact store** with bounded retention.
- **04-10 BIST importer** over the manual-CSV path the policy file names.
- **03-02 Alpaca asset mapping** (M03 rows 015-016, 038-039), mocks and documented shapes.
- Close the remaining PARTIAL and OPEN rows in `M04-gate.md` and re-state its totals.

### Step B. M05 chart page (steps 05-B1 to 05-B19 and 05-02 to 05-05 in `M05-gate.md`)

The engine is built; the page is not. Build what the gate lists, in this order: scale control (B1), volume
(B2), session control (B3), OHLCV legend from canonical decimal strings (B4), source/freshness/lifecycle
badges and status banners (B5), preferences, route query and viewport memory (B6), live wiring through the
shared refcounted `market-socket.ts` plus Go to latest (B7), the accessibility layer (B8), reference-series
lines (B9), mobile toolbar and touch (B10), time-zone control (B14), explicit initial viewport (B15),
automated bundle credential scan (B16), Back restores the previous instrument (B17), theme change without
remount (B18), the adjustment contract with M04 (B19), then visual baselines (B11), the benchmark harness
(B12), real-library layout e2e (B13), screenshot export, and cross-browser runs. Verify against real Coinbase
bars from Step A (05-05). Honour the Strict Mode rule in memory: no `useRef(true)` plus cleanup-only pattern.

### Step C. M06 indicators (`M06-gate.md`, register 06-02 to 06-09)

Checkpoints (M6.74-M6.76) and the seven checkpoint-restore tests, the indicator WebSocket and live section
(items 216-228, riding on Step A's service), weekly/monthly/custom VWAP anchors and equity session anchors,
negative-volume enforcement beyond VWAP, the textual chart summary component with crosshair values,
history prepend without viewport jump, and the performance, reliability and security items 277-300 that are
OPEN. Item 75 (TradingView vectors) only from values a person can cite; otherwise it is an owner item.

### Step D. M07 drawings (`M07-gate.md`, steps 07-B1 to 07-B9 and 07-02 to 07-08)

Make create and delete undoable (design around the server assigning new ids; write the ADR), small missing
tests (07-B2), price-basis switching warnings (M7.57-M7.58), the Fibonacci level-settings editor, layout-
scope and global-symbol event filtering with two real browser tabs, UI behaviour and touch, visual baselines,
performance benchmarks, drawings in the screenshot export, the shared app-level socket, the accessible
object tree and live region, indicator-pane drawings (build, or write the ADR with the exact spec line that
makes the v1 refusal correct), and the nine ADRs, seven runbooks and the M7 doctor.

### Step E. M08 fundamentals (`M08-gate.md`, steps 08-02 to 08-11 and 08-B)

Do the document fetcher and **filing-text store first**: four M10 tools are blocked on it and so are the
statement endpoints. Then the tables for metrics, statements, lines, documents and relationships with
`amendment_of` filled (08-04), statement assembly and `/statements/{type}`, statement tabs and filing detail
page with HTML sanitizing and MIME check (08-03), the hardened inline-XBRL/instance parser (08-05), quarter
derivation using each operand's own version (08-07), backfill policy with an ADR (08-06), the `companyconcept`
endpoint and SEC fair-access fetching, mock-tested (08-02), ticker-to-CIK validation (08-10), cash-roll
reconciliation and `currency=reported` handling (08-11), the KAP adapter from the MKK OpenAPI document
(08-08), and the remaining ADRs and runbooks (08-09).

### Step F. M09 news and events (`M09-gate.md`, steps 09-02 to 09-17 and 09-B/B1)

Wire `news watch` into the always-on service so the collector runs on its own (09-09), the SEC polling
adapter (09-02) and KAP adapter (09-03) mock-tested, the NER rung (09-04), event merge/split/change-primary
admin actions with membership history (09-05), reprocessing by failure record and parser version (09-06),
the KAP isolation ADR and `kap-contract-change` runbook (09-07), health fields and clock-offset monitor
(09-10), calendar sources and scheduler (09-11), event details view and chart-marker popup (09-12),
classifier coverage (09-13), automatic correction/retraction signals (09-17), the parse CPU-time limit
(09-B1), the DST and multi-company tests plus the two `news doctor` gates (09-B), the M10-facing interface
(09-14), and finally the **real full-size load run** (`RUN_LOAD_TESTS=1`) and an hours-long soak, with
durations and numbers recorded (09-08). Do not request BLS URLs; SEC and KAP live stay parked on owner items.

### Step G. Re-verify and re-state

Re-run the whole verification set, update every gate file's totals by script, update `CLOSEOUT.md` and
`docs/PROGRESS.md`, regenerate any generated pages and the OpenAPI contract (drift check), and re-run the
stale-statement sweep (`not built`, `not yet`, `blocked`, `stub`, `deferred`, `unverified`).

## 2. How to work (lessons from pass 1)

- One packet at a time. Spec section first, then tests with the implementation, then a live run, then a
  break-check, then evidence. A row is PASS only with a named test or command you ran, and the named test
  must exist where the row says (the independent re-check found one wrong filename; do not add more).
- Record numbers you observed, never estimates. If a count in a document differs from what you just ran,
  fix the document. Pass 1's recorded 5,440 passed became 5,439 passed / 7 skipped on a re-run; say why a
  skip count moves.
- Do not run DB-heavy work beside the full backend suite. The suite takes about 35 minutes; start it in the
  background and do read-only work meanwhile.
- E2E: specs must archive the lists, layouts and rows they create; check the e2e owner's data is clean
  before a full run. The indicators test in the serial group can poison the shared "Default Analysis" layout
  when it fails mid-way: make its cleanup run in `afterEach`/`finally`, not only at the end, and make the
  drawing-tools test independent of it.
- Use `npx tsc -b` for the web typecheck. Write backslash-heavy edits with the Edit/Write tools, not heredocs.
- Never invent an endpoint or field. If a provider's docs and the spec disagree, follow the spec, write the
  ADR, cite both. Live calls only to read-only public sources, politely, with the generic client name.
- Never send the owner's email anywhere. BLS and SEC polling stay off until the owner decides.
- If a row turns out to be excluded by the spec, cite the file and line, as pass 1 did for Borsa Istanbul
  scraping, tick Parquet and backtest lineage (those three citations were checked and are correct).

## 3. Owner-only items (keep OWNER-ACTIONS.md current, never stop for them)

Contact address for SEC/BLS; Alpaca, FRED, BEA, EIA, Twelve Data and MKK credentials; a model key for M10;
Docker and GitHub Actions runs; manual screen-reader checks; Linux visual baselines; Firefox runtime; GO
decisions for M01 and M02; the commit. For every item you finish around them, write the single step the owner
takes and how you will verify it afterwards. When the owner supplies a key, the first live call and its
comparison against the mock-tested shape is the first thing to run.

## 4. Definition of done for pass 2

1. Every register row is DONE, EXCLUDED with a checked citation, MERGED, or OWNER with a prepared one-step
   action. No row says OPEN or IN PROGRESS.
2. Every gate file (`M01` to `M09`) has zero OPEN or PARTIAL rows except those that are OWNER-blocked or
   spec-excluded, each with its reason; the totals in each file match a script count.
3. The verification set is green, with the numbers you observed: full backend suite against real PostgreSQL,
   `ruff`, `ruff format --check`, `mypy src`, `alembic check`, migration up/down/up, OpenAPI determinism and
   drift, Vitest, `npx tsc -b`, eslint, `vite build`, Playwright (Chromium, plus WebKit), axe, visual,
   layout-shift on the production build, `doctor`, `news doctor`, `data-source-check`, `config-check`.
4. The housekeeping items in section 0 are done or reported.
5. A one-page plain-language report to the owner: per milestone what was missing, what you built, what you
   verified live, what the owner must do next, and what you could not finish and why.

Only when all five are true may you say the foundation is closed. Do not claim it on the strength of a
document you wrote. If you are blocked in a way this prompt does not cover, stop that item, report the exact
blocker and the spec section, and continue with the next one.
