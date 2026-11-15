# Runbook: a filing file failed to parse

## 1. See what failed

```bash
uv run trading-platform fundamentals status
```

Each `FAILED PARSE` line names the artifact (`bulk-archive:<zip>/<member>` for imported files) and the
reason. The command exits 1 while any exist.

## 2. What the system has already done

The raw bytes were stored before parsing and kept; the artifact is marked `FAILED` with the error
(ADR-0022). Nothing was written for that file: no filings, no facts. Other issuers in the same import
are unaffected: an import commits one issuer at a time.

## 3. Find out why

* **The reason names a field** (`unexpected history file name`, `no valid cik`, a length mismatch
  between the parallel arrays): the file is not what the parser accepts. Open the stored file
  (`<DATA_ROOT>/raw/sec/<storage_path>` from `raw_artifacts`) and compare it with a known good one.
* **`not valid JSON`**: the download was cut short or damaged. Download it again.
* **`too large`**: the file is over a parser limit; it is probably not the file you think it is.

If the bytes are fine and the parser is wrong, fix the parser and add the failing file's shape as a
test fixture first (M8.75).

## 4. Reprocess

Re-run the import for that issuer from the same archive; the stored artifact is left alone and a new
fetch record is added:

```bash
uv run trading-platform fundamentals import-bulk --submissions-zip submissions.zip --companyfacts-zip companyfacts.zip --cik <cik>
uv run trading-platform fundamentals normalize --cik <cik>
uv run trading-platform fundamentals status
```

The old `FAILED` record stays as history; `status` lists failed artifacts newest first, so a
successful re-import leaves the failure visible until you have looked at it.

## Not covered

Online ingestion from the SEC (a job that fetches submissions and company facts) is not built. The
client, its declared identity and its rate limiter exist: a 429 or 403 from SEC is handled in
`sec-rate-limit-or-block.md`.
