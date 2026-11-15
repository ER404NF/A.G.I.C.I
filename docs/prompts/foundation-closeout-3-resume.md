# Foundation closeout: resume prompt (use at the start of ANY session that continues the run)

You are the A.G.I.C.I. coding agent. The foundation closeout (M00-M09) spans many sessions. This prompt
makes a fresh session pick up exactly where the last one stopped, without redoing finished work and without
trusting a summary. It sits on top of two files you must read first and obey:

1. `docs/prompts/foundation-closeout.md` (pass 1: scope, banned-words rule, verification set, definition of done)
2. `docs/prompts/foundation-closeout-2.md` (pass 2: the order of work, Steps A to G, housekeeping, how to work)

If this prompt and those two disagree, the stricter one wins.

## 1. Where the run stood on 2026-11-06 (verify, do not trust)

- `docs/evidence/CLOSEOUT.md`: 102 rows; 44 DONE, 42 OPEN, 3 IN PROGRESS, 1 PARTLY DONE, 5 OWNER, 4 EXCLUDED
  (with checked spec citations), 2 MERGED, 1 AUDITED. The gate files still hold roughly 300 OPEN rows
  (M05 about 90, M07 85, M08 114, M09 15, plus M04/M06 leftovers).
- Pass 2 Step A (M04) was about half done: 04-01 Alpaca adapter (ADR-0081), 04-03 always-on live runtime
  (ADR-0082), 04-05 shared rate budget (ADR-0083, migration `a1c3e5f70025`), 04-04 gap repair (ADR-0084) were
  DONE; 04-06 corporate actions and the adjusted-series builder (ADR-0085, migration `a1c3e5f70026`) was
  in progress; 04-08 raw artifact store, 04-10 BIST importer and 03-02 Alpaca asset mapping were not started.
- Steps B to G (M05 page, M06, M07, M08, M09, final re-verification) were not started.
- Last independent check (2026-11-05): backend 5,700 passed / 1 failed / 8 skipped, the one failure a flaky
  assertion on random UUIDs (housekeeping item 7 in pass 2); `ruff`, `ruff format`, `mypy src`, `alembic
  check`, `tsc -b`, eslint and Vitest (1,449) clean. Nothing is committed.

These are the numbers someone else observed. Re-observe them in this session before you rely on them.

## 2. Resume protocol (do these in order, every session)

1. Read `AGENTS.md`, `spec/CODING_ORDER.md`, `spec/SECURITY.md`, the two prompts above, `docs/evidence/CLOSEOUT.md`,
   `docs/evidence/OWNER-ACTIONS.md`, `docs/PROGRESS.md`, and your memory notes. Run `git status` and `git worktree list`.
2. **Recover from an interrupted session.** A previous session may have died mid-edit. Before building:
   - find leftover break-check state: `*.breakbak` and `*.breaklock` files under `apps/` (the runner in
     `scripts/mutation/` mutates a source file and restores it from `.breakbak`). If one exists and no break-check
     is running, restore the original from the `.breakbak`, delete the lock, and re-run that file's tests;
   - find half-applied migrations: compare `alembic heads`, the newest file in `apps/api/migrations/versions`,
     and the dev database's `alembic_version`; run `alembic check`;
   - find processes you do not own that are still running (`api-e2e`, `web-dev`, workers, a stray `pytest`) and
     stop only the ones you started;
   - run `ruff check .`, `ruff format --check .`, `mypy src`, `npx tsc -b`, eslint and the fast unit tests. Any
     red here is yours to fix before new work, and the cause is probably the interrupted edit.
3. **Find the next row.** Take the first row that is not DONE, EXCLUDED, MERGED, AUDITED or OWNER, in the Step order
   of pass 2 (A: M04, B: M05, C: M06, D: M07, E: M08, F: M09, G: re-verify). If a row is IN PROGRESS, read its
   text and the code it names, decide what is actually finished by running its tests, and correct the row before
   you continue. A row's text is a claim; the tests are the evidence.
4. Work it with the loop below. Then take the next row. Do not stop to ask the owner anything the owner-actions
   file already covers.

## 3. The loop for every row

1. Read the exact spec section and the gate rows it closes. Write the requirement in your own words first.
2. Implement it small, with unit, PostgreSQL integration, contract and (for UI) component and Playwright tests.
3. Run it for real: real API, worker and web app, a real browser for UI, a real read-only call for public sources
   (Coinbase needs no key). Mocks prove the code, not that it works.
4. Break-check the new logic with the runners in `scripts/mutation/`: one file at a time, restore, and confirm no
   `.breakbak` or `.breaklock` is left behind before you start the next file.
5. Update, in this order: the gate rows (PASS only with a test or command you ran, and the named test must exist
   exactly where the row says), `CLOSEOUT.md`, `docs/PROGRESS.md`, the ADR, the runbook, the OpenAPI contract and
   generated docs, and your memory note. A session that ends here loses nothing.
6. Run the checks that cover what you touched. Run the full backend suite only when it will not overlap other
   database work, in the background, and read the final line from the output file.

Keep each commit-sized change reviewable. Do not commit or push unless the owner asks.

## 4. Additions from the 2026-11-06 status check

- **Prove migrations both ways.** Pass 1 could not run a full base to head to base round trip because the
  application role cannot create databases. Two new migrations (`a1c3e5f70025`, `a1c3e5f70026`) make that gap
  matter. Create a throwaway PostgreSQL cluster in a temp directory with the installed `initdb` and `pg_ctl` on
  another port (no administrator rights needed), run `alembic upgrade head`, `downgrade base`, `upgrade head`,
  `alembic check`, then stop and delete it. Record the output. Do this once per new migration batch.
- **Count, do not claim.** Pass 2's Alpaca note said 160 unit tests; a function count found 114 (parametrization
  may explain it). For every number you write, take it from `pytest --collect-only -q` or the runner's own summary
  line. Explain every change in a skip count.
- **No stale leftovers.** At the end of every Step, check for: `.breakbak`, `.breaklock`, `*.patch` in the repo root,
  stray scratch files, test data in the e2e owner's account, and unaccounted files under `data/`.
- **A passing run is not enough for a flaky test.** A test that fails once in 5,700 runs is a defect. When you see
  one failure, run it alone three times, read the assertion, find the nondeterminism (random ids, wall clock, ordering,
  a shared row) and remove it. Search for the same pattern.
- **Spec before comfort.** When a row looks like it could be excluded, cite file and line from `spec/`; if you cannot,
  it is not excluded.
- **Owner items accumulate, never block.** For each key, approval or decision you hit, add one concrete step to
  `OWNER-ACTIONS.md` and keep going with the mock-tested path.

## 5. Context hygiene for a long run

Your context will be compacted. After every finished row, make sure the state a fresh session needs is on disk:
the row in `CLOSEOUT.md`, the gate rows, the ADR, and a short memory note (what is done, what is next, any trap
you hit). When you start a new Step, write that Step's plan into its gate file's closing-step table first. Never
leave work half-described in conversation only.

## 6. Finish line

You may declare the foundation closed only when ALL are true, each re-observed in the final session:

1. No `CLOSEOUT.md` row is OPEN, IN PROGRESS or PARTLY DONE. Every other row is DONE, EXCLUDED (citation checked),
   MERGED, AUDITED or OWNER with a prepared one-step action.
2. Every gate file M01 to M09 has no OPEN or PARTIAL row except OWNER-blocked or spec-excluded ones, and its totals
   equal a script count of its rows. A script confirms every test name quoted in the gate files exists in the
   file the row cites.
3. The full verification set from pass 1 section 6 is green with observed numbers, including the full backend suite
   against real PostgreSQL with zero failures, the migration round trip above, Vitest, `npx tsc -b`, eslint,
   `vite build`, Playwright on Chromium and WebKit, axe, visual, layout-shift on the production build, the full-size
   news load run (`RUN_LOAD_TESTS=1`) and the recorded soak, `doctor`, `news doctor`, `data-source-check`,
   `config-check`, `assistant doctor`.
4. No leftover files from section 4, and the stale-statement sweep finds nothing false.
5. A one-page plain-language report for the owner: per milestone what was missing, built, verified live and what the
   owner must do; the commit reminder (nothing is committed); and an honest list of anything you could not finish.

If you cannot finish a row for a reason this prompt does not cover, stop that row, write the exact blocker and
the spec section in `CLOSEOUT.md`, and move on. Do not call anything done that you did not run.
