# Runbook: loading filings from SEC bulk files, normalizing, and reprocessing

For the M8 fundamentals store (`apps/api/src/trading_platform/fundamentals/`). Everything here runs
offline: no command contacts the SEC. The files come from you.

## 1. Load issuers from SEC bulk ZIPs

Download `submissions.zip` and `companyfacts.zip` yourself from the SEC (their fair-access policy
requires a declared contact in the User-Agent, which is why the platform does not download them for
you). Then:

```bash
uv run trading-platform fundamentals import-bulk --submissions-zip submissions.zip --companyfacts-zip companyfacts.zip --cik 320193
```

* `--cik` is repeatable and accepts unpadded CIKs. Leave it out to import every CIK in the archives
  (raise `--max-total-gb` first: the default ceiling is 8 GiB read per run).
* Submissions go in before company facts for the same CIK, so facts find their filings. The
  `*-submissions-NNN.json` history files are imported too.
* One issuer is one transaction. A refused or unparseable member is reported against its CIK and the
  rest carry on. The exit status is 1 if any issuer had a problem.
* Re-running is safe: filings and facts are idempotent. Each run records a new fetch per file and
  stores identical bytes once.

### What the archive guards refuse (and why you may see them)

Printed as `refused <archive>/<member>: <REASON>` and logged as `fundamentals.archive.rejected`.

| Reason | Meaning | What to do |
| --- | --- | --- |
| `UNSAFE_NAME` | the member name is a path (`../x`, `/x`, `C:\x`, `dir/x`) | nothing: it is never opened; a genuine SEC file does not look like this, so suspect the archive |
| `DUPLICATE_NAME` | the same member is listed twice | re-download the archive |
| `TOO_LARGE` | one file inflates past `--max-member-mb` (default 100, the M8.93 figure) | raise it only if you know the file is genuine |
| `EXPANSION_RATIO` | a big file inflates more than `--max-ratio` times (default 200) | suspect a zip bomb; do not raise it for a file you do not trust |
| `TOTAL_CAP` | the run has read its `--max-total-gb` | raise it on purpose, or import fewer CIKs |
| `CORRUPT` / `ENCRYPTED` / `NOT_A_ZIP` | damaged or unreadable | re-download |

The ratio guard and the 8 GiB total are project choices; only the 100 MB per-file cap is a figure
the spec states (M8.93).

### The limit you must know about

Every filing in a bulk file is **first observed now**. The point-in-time rule is
`max(accepted_at, first_observed_at)` (M8.31), so imported history only becomes *knowable* at the
import time. A latest-known read is complete. A read **as of a past date** will not see imported
history. Do not backtest on imported history until an explicit backfill policy exists (it does not).

## 2. Normalize

```bash
uv run trading-platform fundamentals normalize --cik 320193
uv run trading-platform fundamentals normalize --all
```

Normalizing is safe to repeat: normalized facts are immutable and supersession is recomputed from
scratch each run, so a second run reports `+0 normalized`. It prints what was excluded and why, and
how many facts have no known filing time (`without a known filing time`: the filing's metadata is
not ingested yet, so those facts are *not* normalized rather than guessed).

## 3. Check on it

```bash
uv run trading-platform fundamentals status
```

Shows issuers, filings, raw artifacts and bytes by source, raw and normalized fact counts, the last
normalization, and every artifact whose parse **failed** (exit status 1 while any exist). A failed
artifact keeps its raw bytes; fix the parser and re-run the import, which re-reads from the file.

## 4. Reprocessing under a new mapping version (M8.77)

Normalized facts are never rewritten. Their ids include the mapping version, so after
`MAPPING_VERSION` changes in `normalization/mappings.py`, running `normalize` adds a new set of rows
next to the old ones and records a run with the new version.

* **What readers see:** an issuer's *current* mapping version is the one its newest
  `normalization_runs` row recorded. Every read (the API and the supersession pass) is limited to
  it. Until the new run exists, readers keep seeing the old version; an issuer never normalized has no
  facts to read.
* **What stays:** the old rows are not deleted. Compare the two readings in SQL, filtering
  `normalized_financial_facts` on `mapping_version`.
* **Supersession** is computed inside one mapping version, never across versions: a changed reading
  is not a restatement.
* **To go back:** there is no "undo" command. Re-running `normalize` under the old code version
  records a newer run whose mapping version is the old one again, and readers follow it.

## What this runbook does not cover

The online SEC ingestion job (the client exists, the job that uses it does not), amendment lineage (`amendment_of` is never filled), and the KAP
side of M8.
