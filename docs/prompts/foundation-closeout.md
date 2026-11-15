# Foundation closeout: finish M00-M09 completely

You are the A.G.I.C.I. coding agent. The owner wants the foundation (M00 through M09) finished
properly before any new milestone starts. Nothing may be left "for later". Your job in this run is to
go back through every foundation milestone, find everything that was skipped, partial, stubbed,
assumed, or deferred, and finish it with real evidence.

## 0. Scope and ground rules

In scope: M00, M01, M02, M03, M04, M05, M06, M07, M08, M09.
Out of scope: M10-M17. Do not add M10 features. Keep the M10 prototype green (its tests must still
pass) and do not change its behaviour except where a foundation fix requires it. M11-M17 stay untouched.

Read first, in this order: `AGENTS.md`, `spec/CODING_ORDER.md`, `spec/SECURITY.md`,
`spec/ACCEPTANCE.md`, then each milestone's `spec/milestones/Mxx.md` and `spec/tasks/Mxx/` as you reach
it. The spec is frozen and authoritative; later explicit corrections inside a milestone file win over
earlier text. Your standing memory instructions from the owner also apply (autonomous build, downloads
allowed, break-check hygiene, `npx tsc -b` for the web typecheck, the BLS rule, and so on).

Hard rules, all from `AGENTS.md`, restated because they are the ones most likely to be tested:

- Never invent APIs, fields, endpoints, limits, or provider capabilities. If the spec does not give a
  schema and you cannot verify it from the provider's current official documentation or a real
  read-only call, say so and record it as unverified. Do not guess.
- Never disable, skip, loosen, or delete a test to make something pass. Fix the code or fix the test's
  genuinely wrong expectation and say why in the evidence.
- No LIVE trading, no broker credentials near AI components, no silent degradation of realtime data,
  point-in-time semantics preserved everywhere.
- Do not change dependency major versions without an ADR. Reverify versions before installing.
- Do not commit or push unless the owner tells you to. Do not send the owner's email address to any
  third party. Do not request any BLS URL (see the BLS memory note); verify only against `fed_press`,
  `fed_speeches`, `ecb_press` for live feed checks.
- Work one packet at a time, small changes, tests added with the implementation, evidence and
  `docs/PROGRESS.md` updated before you mark anything done.

## 1. The banned words rule

You may not close an item with "deferred", "follow-up", "later", "future work", "not needed yet", or
"out of scope" unless one of these is true, and you write which one next to it:

1. The frozen spec itself says it is out of scope or belongs to a named later milestone (cite file and
   section).
2. It needs something only the owner can supply (see section 4). It then goes in the owner-actions
   file, prepared so the owner's step is as small as possible.
3. It is physically impossible in this environment after you re-tested the blocker this session.

Never carry a blocker forward from a previous note without re-testing it. Earlier sessions repeatedly
called things "blocked" (no database, no Node, no chart library) that were not blocked. Check first:
run the command, try the install, make the real call.

## 2. Phase 0: audit before building (do this first, finish it, then build)

Create `docs/evidence/CLOSEOUT.md`. For each milestone M00-M09:

1. Re-read the milestone's Definition of Done and its acceptance-test list in the spec.
2. Compare against `docs/evidence/` for that milestone (gate file, evidence file) and against the code.
   M05, M07, M08 and M09 have no gate file: create one in the same format as `M04-gate.md` and
   `M06-gate.md`, with one row per spec checkbox or test intention.
3. List every row that is not PASS, plus every place the code or docs say stub, TODO, placeholder,
   "not implemented", "not built", "unverified", "assumption", "fixture only", "mock only", or "partial".
   Grep for those words across `apps/`, `config/`, `docs/`, and `spec/`-referenced files. Also read the
   "what is not evidenced" sections.
4. Classify every item:
   - A: buildable and verifiable here, do it.
   - B: needs a download or install (packages, reference data), do it (downloads are allowed; pin
     versions, keep dev-only tools in dev dependency groups, ADR for any major-version surprise).
   - C: needs a real read-only call to a public source to verify, do it carefully and politely (rate
     limits, identifying user agent without the owner's email, no BLS/SEC while the contact-email
     question is open).
   - D: needs the owner. Goes to `docs/evidence/OWNER-ACTIONS.md`.
5. The register must be complete before you start building. Do not start Phase 1 with an item unlisted.

The audit is not limited to the seed list in section 3. The seed list is what I already know is
missing; your audit exists to find what I do not know about.

## 3. Seed list of known gaps (start here, then add what the audit finds)

**M00 - data sources**
- Wire `data_sources/retry.py` into every REST client that lacks it.
- Add `health()` to FRED, BLS, ECB, Frankfurter, GDELT, Federal Reserve RSS, Treasury. Make the
  rate-limit coordinator and cache cover every provider that has a documented limit or immutable data;
  add SEC filing-document and Company-Facts caching now that a storage layer exists.
- Close the SEC `CompanyFactDatapoint` / `RecentFiling` gap against M0.46 (validate the real payload
  strictly instead of from hand-extracted keys).
- ECB: re-run the live spot-check that returned HTTP 503 and record the result.
- Instrument the metrics in `docs/architecture/metrics.md` (M0.47), or show the spec allows
  documentation only.
- BEA, EIA, Twelve Data REST client, KAP/MKK client, Borsa Istanbul, yfinance live integration: for each,
  check the current official documentation and either build it from verified endpoints or record, with
  the source, why the spec forbids or cannot support it. "No endpoint in the spec" is not an answer if
  the provider's own docs have one.

**M01 - foundation**
- `observability/request_context.py`: either move the middleware to the reserved path with the
  exception-handler interaction still tested, or accept the deviation in an ADR and update the layout test.
- CSP / `default-src 'none'` on JSON responses and any other M1.31 header still missing; implement
  and live-check.
- Re-test Docker availability. If absent, prepare the Docker path (Dockerfiles for api/worker/web,
  `compose.yaml` services) as far as can be checked without Docker, and put "run `docker compose up`
  and `docker compose config`" in owner actions.
- Clean-checkout bootstrap run (fresh clone into a temp directory, follow the README only, in a
  scratch database). Record every deviation and fix the docs or scripts.
- Workflows: validate every `.github/workflows/*.yml` as far as possible locally (for example `act` if
  installable, otherwise schema validation); real Actions run goes to owner actions.

**M02 - login and shell**
- Do every part of the M2.61 accessibility checklist that can be automated or measured (200% zoom,
  forced-colors / high-contrast emulation, keyboard-only flows, screen-reader name/role audit through
  the accessibility tree). Only the parts that truly need a person go to owner actions, listed item by
  item.
- Linux visual baselines: generate them if a Linux environment (WSL, container) can be had; otherwise
  owner/CI action.

**M03 - instruments**
- Build the two OPEN sources (Nasdaq funds, Alpaca mapping) from verified file formats and docs. The
  Alpaca part that needs credentials is built against documented shapes and mocks, and live
  verification goes to owner actions.
- Verify every URL and field name in `config/instrument_master.yaml` and the Coinbase / ECB / Treasury
  parsers against the live sources (read-only), then run the live-source tests with
  `RUN_LIVE_SOURCE_TESTS=1`. Fix parsers where reality differs from the assumption, with fixtures
  refreshed from real responses.

**M04 - market data (not closed: 36/43, 5 partial, 2 open)**
- Build the Alpaca Basic/IEX adapter (REST history and WebSocket) from the current Alpaca docs, with
  every limit in `providers/limits.py` re-verified against the docs and cited, not assumed.
- Replace the scripted-provider backfill proof with a real-provider run (Coinbase needs no key).
- Build the always-on live market-data service (M4.66-M4.67) that runs alongside the API, with
  graceful shutdown, health, and the "never silently degrade" rule.
- Build the BIST importer the policy file refers to, if the spec calls for it.
- Resolve all 5 PARTIAL and 2 OPEN rows.

**M05 - chart**
- Write the full gate file, then close every row (library lifecycle under React Strict Mode, resize,
  crosshair, live updater, attribution/NOTICE handling M5.3, the v5 API foot-gun checks M5.6, history
  loading, timeframe availability, screenshot/visual tests). Verify against real data from M04.

**M06 - indicators (not closed: 300 test intentions)**
- Install NumPy and TA-Lib in a dev-only group and turn every "parity" item OPEN into a real
  comparison (items 74, 75, 91, 107, 122, 138, 156, 180, 190).
- Build checkpoints (M6.74-M6.76) and the checkpoint-restore tests (41, 56, 71, 89, 155, 178, 199).
- Build the indicator WebSocket and the live section (items 216-228), the weekly / monthly / custom
  VWAP anchors (143-145), negative-volume enforcement beyond VWAP (21), and the textual chart summary.
- TradingView reference vectors (75): obtain only from documented, citable sources; otherwise owner action.

**M07 - drawings**
- Shared app-level socket, drawings in indicator panes (or an ADR citing the spec line that makes the
  v1 refusal correct), price-adjustment switching warnings (M7.57-M7.58). Write the gate file.

**M08 - fundamentals and filings**
- SEC online fetching (submissions, company facts, bulk) with the SEC's fair-access rules: this needs
  the owner's contact address in the user agent, so build it fully, test it with mock transports and the
  offline path, and put the one-line configuration step in owner actions.
- Statements and documents endpoints, statement tabs, narrative diff, and a filing-text store. The
  filing-text store matters beyond M8: four M10 tools are blocked only because it does not exist.
- The remaining runbooks and ADRs the spec lists. Write the gate file.

**M09 - news and events**
- SEC polling and KAP adapter (KAP: follow the spec, do not claim a free official REST API until access
  and terms are verified; implement what is verifiable and report the rest).
- Entity recognition (NER) as specified, event merge / split / change-primary-source admin actions
  (M9.17) with the membership history they need, parser-version reprocessing, the missing eleventh
  runbook, and the hours-long soak run (really run it, record duration and results).
- Items that depend on M10 (AI research mode): list them in the register as dependent on M10, with the
  exact interface M9 must expose, and finish the M9 side.
- BLS and SEC live polling stay parked on the contact-email question: build, test offline, owner action.

Anything the audit finds that is not on this list gets the same treatment.

## 4. Owner-only items (the only legitimate stopping points)

Write `docs/evidence/OWNER-ACTIONS.md` with, for each: what is needed, why only the owner can do it,
the exact command or setting, how you will verify it afterwards, and what is already prepared. Expected
entries: a contact email for SEC/BLS user agents; Alpaca and model-provider keys (stored per the secrets
policy, never in a repo file); Docker and GitHub Actions runs; the manual parts of the accessibility
checklist; GO decisions for M01 and M02; committing the work. Do not stop the whole run for these. Finish
everything around them and keep going.

## 5. Phase 1: build, in milestone order

Work M00 -> M09 in order, because later milestones consume earlier ones (the M4 provider affects M5, M6,
M7; the M8 filing store affects M9). For each item:

1. Read the exact spec section. Write down what it requires in your own words in the evidence entry.
2. Implement it. Add unit, integration (real PostgreSQL), contract, and where there is UI, component and
   Playwright tests. Use the existing patterns (throwaway-schema Postgres fixtures, `settings_factory`).
3. Verify it live where it touches the outside world or a browser: start the real API, worker and web
   app, call the real endpoint, load the real page. Passing unit tests do not count as "works"; earlier
   sessions found real bugs (origin mismatches, event-loop policy, doubled URL prefixes) only this way.
4. Run a break-check on new logic (introduce the bug the test should catch, confirm the test fails,
   restore), using the runners in `scripts/mutation/`, one run per file, restore from `.breakbak`.
5. Update the milestone's evidence file, its gate file row (PASS only with a named test or command that
   was run), `docs/PROGRESS.md`, traceability, and add an ADR for every real decision.
6. Run the full verification set (section 6) before moving to the next milestone.

If a spec section conflicts with reality (a provider changed, a field differs), do not silently pick one.
Record the conflict, follow the spec unless it is demonstrably impossible, and write an ADR for any
deviation, citing the evidence.

## 6. Verification set (must be green at the end of every milestone and at the very end)

- Backend: `pytest` (full, including PostgreSQL integration), `ruff check`, `ruff format --check`,
  `mypy src`, `alembic check`, a migration upgrade / downgrade / upgrade cycle on a scratch database,
  OpenAPI export determinism and the contract drift check, coverage gate.
- Web: Vitest, `npx tsc -b` (not `tsc --noEmit`), eslint, `vite build`, Playwright E2E against the real
  stack, axe on every route, visual suite with baselines updated only for deliberate changes.
- CLI: `trading-platform doctor`, `news doctor`, `data-source-check`, `config-check` all PASS.
- Live: the opt-in live-source tests that are safe to run (`RUN_LIVE_SOURCE_TESTS=1`,
  `RUN_LIVE_MARKET_SOURCE_TESTS=1`), recorded with date and result.
- The M10 prototype's suite still passes.

Record actual numbers in the evidence files. Never write a count you did not just observe.

## 7. Definition of done for this run

The run is complete only when all of these are true:

1. `CLOSEOUT.md` has every audited item with a final state, and no item is "OPEN" or "PARTIAL" without
   an owner-action entry or a cited spec exclusion.
2. Every foundation milestone M00-M09 has a gate file whose rows are PASS / PASS-with-stated-caveat, or
   owner-blocked.
3. The verification set in section 6 is green, with the numbers recorded.
4. Stale statements are gone: grep the docs and source docstrings for "not built", "not yet", "blocked",
   "stub", "deferred" and fix any that are no longer true. `docs/PROGRESS.md` matches the code.
5. `OWNER-ACTIONS.md` is complete and each entry is a single, concrete step.

Final report to the owner, plain language, at most one page: per milestone, what you found missing, what
you built, what you verified live, and the owner-action list. State plainly anything you could not
finish and why. Do not claim a milestone is closed on the strength of a document you wrote; claim it only
on commands you ran.

If at any point you are blocked in a way not covered here, stop that item, report the exact blocker and
the spec section, and continue with the next item.
