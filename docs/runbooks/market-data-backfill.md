# Runbook: market-data backfill (M4.149)

When: a chart or an indicator needs bars that are not stored yet, or a series has a hole.

All commands run from `apps/api`: `uv run trading-platform market-data [--json] <command>`.

## 1. Plan first (changes nothing)

```
market-data backfill --instrument <uuid> --timeframe 3600 --start 2026-11-01T04:00:00Z --end 2026-11-03T04:00:00Z --dry-run
```

The report names the instrument, the provider the resolver chose and its quality class, the stored
coverage, the missing intervals (epoch nanoseconds), the estimated number of provider requests and the
provider's assumed limits. `estimated_provider_requests: 0` means the range is already covered.

## 2. Fetch

```
market-data backfill --instrument <uuid> --timeframe 3600 --start ... --end ... --execute
```

This contacts the resolved provider. Verified on the real Coinbase Exchange public REST (no key) on
2026-11-03: BTC-USDT, one hour bars, 48 hours: `bars_written: 45`, `chunks_fetched: 1`; a rerun planned 0
requests; the stored bars equaled the provider's candles exactly (`docs/evidence/M04-gate.md`). Alpaca's
adapter is built (ADR-0081) but has never fetched from the real service: without the owner's keys the plan says
`Alpaca is not configured` and nothing is enqueued; with keys, `--execute` calls `GET /v2/stocks/bars` on the IEX
feed (never the SIP feed), pages by token, and gives each intraday bar the session from the stored `US_EQUITY`
calendar (`market-data calendar-refresh` stores it, see `market-data.md` 5a). With no calendar stored intraday
bars are stored `UNKNOWN`, the result says how many, and regular-hours queries leave them out; daily bars are stored `REGULAR` with a warning saying why.

* `bars_written: 0` with `chunks_fetched >= 1` means the provider answered with nothing for that window
  (Coinbase answered an empty list for BTC-USDC); nothing is invented and the gap is recorded as
  unresolvable once the provider has answered the whole window.
* `paused_reason` is set when the disk quota (`MARKET_DATA_MAX_LOCAL_GB`) or a provider limit stops the run;
  free space or wait, then rerun: it resumes from what is still missing.
* One provider request is made per window of at most 300 candles (Coinbase), spaced by the limiter.

## 3. Through the API

`POST /api/v1/market-data/backfills` plans the same way and enqueues one idempotent
`market_data.backfill` job (a worker must be running); `GET /api/v1/market-data/backfills/{job_id}` shows
the outcome. A repeat while the job is pending is the same job.

## 4. Check the result

```
market-data coverage --instrument <uuid>
market-data fsck
```

`fsck` must report no issues (`docs/runbooks/market-data-fsck.md`).

## Known limit

The planner trusts stored coverage rows. If a Parquet file was lost, coverage still claims its range and a
plain backfill sees nothing missing (see `market-data-fsck.md`, `MISSING`).
