# Runbook: market-data fsck (M4.149)

When: after a crash, a disk cleanup, a restore, or any doubt that the Parquet files and the database agree.

```
cd apps/api
uv run trading-platform market-data --json fsck            # report only
uv run trading-platform market-data fsck --clean-temp      # also delete abandoned temp files
```

Exit 0 and `"issues": []` is healthy. Nothing is deleted except temp files, and only on request.

| Issue | Meaning | What to do |
|---|---|---|
| `MISSING` | the database registers a file that is not on disk | restore the file from backup. If it is gone for good, a plain `backfill` will NOT refill it: the planner trusts the stored coverage rows, which still claim the range (found 2026-10-18 when a data root under `%TEMP%` was partly cleaned). There is no repair command yet (CLOSEOUT 04-04). In a throwaway database delete the manifest rows of the missing files and the coverage rows of the series, then backfill; never do that to data you cannot refetch |
| `UNREGISTERED` | a file is on disk but not in the manifest (a crash between publish and register, or a compaction crash) | safe to leave: reads stay correct. Rerunning the same ingest or compaction registers or removes it |
| `HASH_MISMATCH` | the file's content differs from its registered SHA-256 | treat as corruption: restore from backup, rerun `fsck` |
| `SCHEMA_MISMATCH` / `CORRUPT` | the file cannot be read as a bar file | move it aside, backfill the affected range |
| `TEMP_LEFTOVER` | an abandoned temp file from a crashed write | `fsck --clean-temp` |

After any repair: `market-data coverage --instrument <uuid>` and a backfill dry run should agree with what
you expect (`market-data-backfill.md`).
