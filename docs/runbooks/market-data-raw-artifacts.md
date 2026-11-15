# Runbook: raw provider artifacts (M4.54, M4.62, M4.126; CLOSEOUT 04-08; ADR-0086)

Every REST answer a backfill parsed is kept exactly as the provider sent it, so a bar that looks wrong can be
traced to the provider's own words. The files are under `data/raw/market_data/`:

```
rest_bars/provider=<id>/feed=<id>/date=<UTC day fetched>/<sha256 of the body>.json.gz
```

Each has a row in `market_data_raw_artifacts`: provider, feed, instrument, timeframe, the window asked, the
request (method, host, path, query: never a header or a key), the HTTP status, the size, the hash.

## Reading one

```
cd apps/api
uv run python -c "import gzip,sys; sys.stdout.buffer.write(gzip.decompress(open(sys.argv[1],'rb').read()))" <file>
```

The hash in the file name is the SHA-256 of that output. `market-data fsck` checks the Parquet tree, not this one.

## How much is there

```
uv run trading-platform market-data raw-artifacts
uv run trading-platform market-data doctor      # line `raw_artifacts`: ok, or WARNING at 85% of the cap
```

The cap is `MARKET_DATA_RAW_MAX_LOCAL_GB` (default 10; the spec asks for "a configurable disk cap" and gives no
number for this tree).

## When it is over the cap

```
market-data raw-artifacts --prune              # the plan: what would go, what stays because it is unverified
market-data raw-artifacts --prune --execute    # deletes the oldest VERIFIED artifacts until the tree fits
```

Only an artifact whose window is covered by stored canonical RAW bars AND whose file still hashes to its manifest
row is ever deleted. `kept unverified` lists the others: they stay even if the tree remains over the cap (the fix is
to backfill their window, or raise the cap). `mismatch` lines name a file that no longer matches its row (damaged or
edited): it is not touched; investigate before deleting. The manifest row of a pruned artifact stays, marked
`pruned_at`.

## What is not here

The trade and quote WebSocket journals and error-body copies are not kept (ADR-0086: tick capture is optional,
M4.127; errors are redacted by design, M4.146).
