# Market-data operations runbook (M4)

This is the overview. One runbook per task lives beside it, named as M4.149 asks:
[backfill](market-data-backfill.md), [live reconnect](market-data-live-reconnect.md),
[gap repair](market-data-gap-repair.md), [compaction](market-data-compaction.md), [fsck](market-data-fsck.md),
[Borsa Istanbul manual import](bist-manual-data-import.md), [yfinance](yfinance-personal-source.md),
[reference-data refresh](reference-data-refresh.md).

Only `backfill --execute`, `stream-test` and `reference-data refresh` contact a provider; the rest is local.
Real Coinbase adapters exist (REST candles and the public WebSocket; run against the live service). Alpaca's REST
adapter and WebSocket transport exist too, built from Alpaca's documentation; **they have never been run against
Alpaca** because that needs the owner's keys (`ALPACA_API_KEY_ID`, `ALPACA_API_SECRET_KEY` in the git-ignored `.env`).

All commands: `cd apps/api && uv run trading-platform market-data [--json] <command>`.

## 1. Is it healthy? — `doctor`

```
market-data doctor
```

Checks the database, that the data root is writable, and that Parquet + DuckDB work (an empty read
round trip). Prints whether Alpaca credentials are configured (a yes/no, never the value), which
provider adapters are registered, and `calendar_us_equity` (how many U.S. session rows are stored: see 5a). The `disk_cap` line compares the size of the Parquet tree with
`MARKET_DATA_MAX_LOCAL_GB` (default 50): `ok` below 85%, `WARNING` from 85% (exit stays 0 - free space
or raise the quota), `FAILED` at 100% (exit 1; a backfill has already stopped by then and reports
`paused_reason` - rerun it after freeing space and it resumes from what is still missing). Exit 1 if
any local check fails.

## 2. Do the files and the database agree? — `fsck`

```
market-data fsck            # report
market-data fsck --clean-temp   # also delete abandoned temp files from crashed writes
```

| Issue | Meaning | What to do |
|---|---|---|
| `MISSING` | the database registers a file that is not on disk | restore the file from backup. If it is gone for good, a plain `backfill` will NOT refill it: the planner trusts the stored coverage rows, which still claim the range, so it sees nothing missing (found 2026-10-18 when a data root under `%TEMP%` was partly cleaned: coverage said January-October, the chart held only the newest 27 bars). There is no repair command yet. In a throwaway database, delete the manifest rows of the missing files and the coverage rows of the series, then backfill; never do that to data you cannot refetch |
| `UNREGISTERED` | a file is on disk but not in the manifest (orphan of a crash between publish and register, or a compaction crash) | safe to leave: reads stay correct. Re-running the same ingest/compaction registers or removes it |
| `HASH_MISMATCH` | file content differs from the registered SHA-256 | treat as corruption: restore from backup, then rerun `fsck` |
| `SCHEMA_MISMATCH` / `CORRUPT` | the file cannot be read as a bar file | move it aside, backfill the affected range |
| `TEMP_LEFTOVER` | abandoned temp file from a crashed write | `fsck --clean-temp` |

Nothing is ever deleted automatically except temp files on request.

## 3. Too many small files — `compact`

```
market-data compact                       # every fragmented partition
market-data compact --partition <path>    # one partition
```

The merged file is written and verified first, registered in one transaction, and only then are the old
files deleted. If it is interrupted, run it again: it is idempotent (before the commit the merged file
shows as `UNREGISTERED`, after it the old files show; a rerun heals both).

## 4. What do we have? — `coverage`, `gaps`

```
market-data coverage --instrument <uuid>
market-data gaps [--instrument <uuid>] [--status OPEN|WAITING_PROVIDER_WINDOW|RESOLVED|UNRESOLVABLE]
```

* Coverage lists intervals that were *asked for and answered*. Coverage does not mean complete: gaps
  are recorded separately.
* A gap is `OPEN` until data fills every bucket of it (`RESOLVED`), or a provider that answered the whole
  window still lacks buckets (`UNRESOLVABLE`: the provider has nothing, no bar is invented).
* `WAITING_PROVIDER_WINDOW` = the gap ends inside the window the provider withholds (Alpaca: newest 15
  minutes). It waits; it is never fabricated.
* Reasons are `UNKNOWN` unless an independent fact explains them (`WS_DISCONNECT`, `SEQUENCE_GAP`,
  rate limit).

## 5. What would a backfill do? — `backfill --dry-run`

```
market-data backfill --instrument <uuid> --timeframe 60 --start 2026-01-01 --end 2026-01-02 --dry-run
```

Reports the instrument, the source the resolver chose (and its quality), existing coverage, the missing
intervals, the estimated number of provider requests, the recorded provider limits, warnings (for example
"Alpaca is not configured", "no adapter for yfinance exists in this build", "newest window withheld") and an upper-bound row estimate.
It changes nothing. `--execute` fetches the missing bars from the resolved provider (see
`market-data-backfill.md`); a provider without an adapter is reported, never guessed.

Through the API, `POST /api/v1/market-data/backfills` does the same planning and enqueues one
idempotent `market_data.backfill` job when there is something fetchable and an adapter exists;
`GET /api/v1/market-data/backfills/{job_id}` shows the outcome. A repeat request while the job is
pending is the same job; a failed job does not block a deliberate retry.

## 5a. Which session is a U.S. bar in? — `calendar-refresh`

```
market-data calendar-refresh --start 2026-01-01 --end 2026-12-31            # report only
market-data calendar-refresh --start 2026-01-01 --end 2026-12-31 --execute  # contacts Alpaca
```

Without `--execute` nothing is contacted or changed: it reports how many session rows are stored for the
range and the request it would make. With it, the command asks Alpaca's calendar
(`GET https://paper-api.alpaca.markets/v2/calendar`, both dates inclusive, needs the Alpaca keys), parses it
and stores one pre-market, regular and after-market row per day (`market_sessions`, venue group
`US_EQUITY`). A re-run overwrites a day's times (an early-close correction lands) and removes stored days
the answer no longer lists (a closure announced later). It removes nothing when the answer looks wrong:
rows it could not read, days outside the range asked for, or an empty answer for a range that has stored
days; the report says so. Alpaca documents the calendar from 1970 to 2029 and the command refuses a range
outside that. **Never run against the real service yet** (OWNER-ACTIONS 2): the first run also confirms that
plain `YYYY-MM-DD` dates mean what the client assumes.

Why it matters: an intraday Alpaca bar gets its session from these rows. With none stored, backfilled
intraday bars are stored `UNKNOWN` (the result says how many) and a regular-hours query leaves them out.
`market-data doctor` shows `calendar_us_equity`: the stored row count and date range, or `none stored`.

## 6. Sources and limits

`docs/generated/market-data-sources.md` (regenerated by
`cd apps/api && uv run python ../../scripts/generate_market_data_sources.py`, checked by a contract test)
lists every provider, its quality class, the purposes it may serve, its limits and where each provider's
numbers come from. Alpaca's were read from its documentation on 2026-11-05 and Coinbase's from its
documentation and a live run; none of Alpaca's has been confirmed by calling it, and Yahoo's are still
assumptions (`providers/limits.py` is the one place to correct them, each entry has a `provenance` line).

## 7. Performance check

```
cd apps/api && uv run python ../../scripts/bench_market_data.py
```

Synthetic data, no network. Compare with the targets printed beside each number and record the run in
`docs/evidence/M04-gate.md`.

## Not covered yet (no code exists)

A `source-health` command and the BIST bulletin parser (M4.27, needs a real saved file: OWNER-ACTIONS 11) are not built. Raw provider answers are kept and capped (`market-data-raw-artifacts.md`); corporate actions and the split-adjusted series are `market-data-corporate-actions.md`; a hand-saved Borsa Istanbul daily file is stored by `bist-manual-data-import.md`. The
always-on live pipeline (04-03) and the automatic gap repair (04-04) exist: see `market-data-live-reconnect.md`
and `market-data-gap-repair.md`.
