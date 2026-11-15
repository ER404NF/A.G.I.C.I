# Runbook: market-data compaction (M4.149)

When: many small Parquet fragments have piled up (many ingests, live writes), or reads are slower than the
benchmark (`scripts/bench_market_data.py`).

```
cd apps/api
uv run trading-platform market-data compact                      # every fragmented partition
uv run trading-platform market-data compact --partition <path>   # one partition
uv run trading-platform market-data fsck                         # must be clean afterwards
```

How it stays safe: the merged file is written and verified first, registered in one transaction, and only then
are the old files deleted. If it is interrupted, run it again: it is idempotent. Before the commit the merged
file shows in `fsck` as `UNREGISTERED`, after it the old files show; a rerun heals both
(`market-data-fsck.md`).

Compaction never changes a value: bars keep their revision, origin and quality, and raw and adjusted series
stay apart (`adjustment_mode` is part of the key).

Run it when nothing is writing the same series (a running backfill or the live sink); the code does not
serialize them for you.
