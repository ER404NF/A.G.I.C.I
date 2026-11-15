# Manual import (`manual_csv`)

**Purpose:** First-class provider for user-supplied data (broker
exports, purchased data) where no official free API exists.
**Cost:** Free (it's the user's own file).
**Rights/usage limitations:** Whatever rights the user's own source data
carries — not this project's concern to police beyond recording
`source_url`/`notes` in the manifest.
**Account creation:** None.
**Authentication:** None.
**Base URLs:** N/A — local filesystem (`data/imports/{inbox,accepted,rejected}/`).
**Example request:** N/A — reads a local CSV + manifest.
**Example response location:** `apps/api/tests/fixtures/data/manual_import/`
**Rate limits:** N/A.
**Coverage:** Any asset class/market the manifest declares.
**Known gaps:** Only `manual_csv` (`ohlcv_v1` schema) implemented;
`manual_json`/`manual_parquet` are named by the spec but not given a
schema to implement against yet. The CSV column layout itself
(`date,open,high,low,close,volume`) is this project's own documented
interpretation, not a spec-mandated exact format.
**Canonical mapping:** `providers/manual_import/csv_provider.py` →
`OHLCVBar`, `source="manual_csv"`, `adjustment` from the manifest.
**Retry policy:** N/A.
**Cache policy:** N/A — files are moved, not re-fetched.
**Point-in-time concerns:** N/A — data is as of the manifest's own
`first_row_date`/`last_row_date`.
**Health check:** N/A.
**Tests:** `apps/api/tests/unit/providers/manual_import/`
**Official documentation URLs:** N/A (internal mechanism, M0.28).
**Last verified date:** N/A — not an external source.
