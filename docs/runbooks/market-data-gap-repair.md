# Runbook: market-data gap repair (M4.149; CLOSEOUT 04-04; ADR-0084)

A gap is a recorded hole in a series: `market_data_gaps` rows with a reason and a status. Gaps are never
filled by guessing: a repaired gap has real provider bars in it, nothing else.

```
cd apps/api
uv run trading-platform market-data gaps [--instrument <uuid>] [--status OPEN|WAITING_PROVIDER_WINDOW|RESOLVED|UNRESOLVABLE]
uv run trading-platform market-data coverage --instrument <uuid>
uv run trading-platform market-data repair-gaps [--gap <uuid>] [--limit N] [--execute]
```

| Status | Meaning | What to do |
|---|---|---|
| `OPEN` | not repaired yet, or the last attempt could not finish | nothing: the live runtime queues the repair; or run `repair-gaps` |
| `REPAIRING` | a repair is running (or died; it is queued again after its backoff) | nothing |
| `WAITING_PROVIDER_WINDOW` | the gap ends inside the window the provider withholds (Alpaca: newest 15 minutes) | nothing: it is tried again after the backoff |
| `RESOLVED` | the provider's history for the window holds bars (counts written on the row) | nothing |
| `UNRESOLVABLE` | the provider answered and holds nothing, or the window is older than it serves | nothing can be done; the gap stays visible and no bar is invented |

Reasons are `UNKNOWN` unless an independent fact explains them: `WS_DISCONNECT` (the live stream dropped),
`SEQUENCE_GAP`, rate limit. Only `WS_DISCONNECT` and `SEQUENCE_GAP` are repaired automatically.

## What happens on its own

The process that owns the live lease (the API with `MARKET_DATA_LIVE_ENABLED=true`) scans every
`MARKET_DATA_GAP_SCAN_SECONDS` (default 60) and queues one `market_data.gap_repair` job per gap that is due.
The worker (`uv run trading-platform worker`) runs it: it plans the window like the API's backfill, fetches what
is missing through the provider's REST history with the shared rate budget, and writes the outcome on the gap
(`details.repair`: outcome, provider, feed, `bars_found`, `bars_written`, time). Nothing runs the job if no
worker is running: the jobs wait in the `jobs` table (`GET /api/v1/jobs/{id}` shows one).

Attempts back off: 5 minutes, doubling, at most an hour. After 10 attempts that reached the provider the
scanner stops and `market-data doctor` shows `live_gap_repair: ATTENTION ...`.

## By hand

```
market-data repair-gaps                       # lists the gaps that are due; contacts nothing
market-data repair-gaps --execute --limit 5   # repairs them now (contacts the provider)
market-data repair-gaps --gap <uuid> --execute  # one gap, even if its backoff or attempt limit says wait
```

Reading `details.repair.outcome`: `BLOCKED` = nothing could be requested (no source, no adapter, no keys, a
rejected login); `ERROR` = the provider failed and the queue retries; `PAUSED` = the disk guard stopped it;
`WAITING_PROVIDER_WINDOW`, `RESOLVED`, `UNRESOLVABLE` are results. A repair that could not be requested at all
does not use up the 10 attempts.

A range that is not a recorded gap can still be fetched with `market-data backfill`:

```
market-data backfill --instrument <uuid> --timeframe <seconds> --start <start> --end <end> --dry-run
market-data backfill --instrument <uuid> --timeframe <seconds> --start <start> --end <end> --execute
```

The report counts `gaps_resolved` and `gaps_unresolvable`. The report's intervals are epoch
nanoseconds; the command takes ISO 8601.

## What this does not cover

A gap that exists because a Parquet file was lost is not a recorded gap at all (`market-data-fsck.md`,
`MISSING`). Gaps of other reasons (`REST_MISSING_BUCKET`, `SOURCE_MISSING`, ...) are closed by the backfill that
fetches their series.
