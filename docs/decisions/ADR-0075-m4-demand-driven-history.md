# ADR-0075 --- M4: history is fetched when it is asked for, and only the part that is missing

Status: Accepted (recorded by the foundation closeout, 2026-11-03, for a decision built earlier in M4)

Date: 2026-11-03

## Context

A free provider plan allows few requests and a local disk is finite; downloading every series in advance wastes both.

## Source requirements

`spec/milestones/M04.md` (M4.150 names this ADR); `docs/evidence/M04-gate.md` rows: 'Backfill demand-driven'.

## Decision

1. A backfill is planned against stored coverage and open gaps (`marketdata/backfill.py`); only the missing intervals are requested, in windows the provider allows.
2. `--dry-run` shows the plan and the estimated number of provider requests; a covered range plans 0.
3. Disk quota (`MARKET_DATA_MAX_LOCAL_GB`) and provider limits pause a run with a stated reason, and a rerun resumes.

## Alternatives considered

* Bulk-download everything: against the zero budget.
* Fetch on every chart open: wasteful and rate limited.

## Consequences

Coverage rows are trusted: if a file is lost the planner still believes the range is covered (documented in `market-data-fsck.md`; repair is CLOSEOUT 04-04). Verified live on Coinbase on 2026-11-03.

## Security/risk impact

Provider requests are bounded by the limiter and the plan.

## Migration/rollback

No schema or behavior change is made by this record.

## Revisit trigger

A provider with bulk files that make a different strategy cheaper.

## Verification sources

`marketdata/backfill.py`; `tests/integration/test_marketdata_backfill_postgres.py`; the 2026-11-03 live backfill (M04-gate).
