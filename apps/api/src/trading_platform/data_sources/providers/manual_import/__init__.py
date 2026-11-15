"""Manual import — a first-class provider, not an ad-hoc script.

Source: spec/milestones/M00.md M0.28. Because some Turkish (and other)
data is not zero-cost through official APIs, `manual_csv`/`manual_json`/
`manual_parquet` are implemented as real providers with a validated
manifest, so future users can plug in broker exports or purchased data
without changing strategy code.

Location (matches the existing repo scaffold, and M1.4.2's `DATA_ROOT`
env var once M01's config system exists):

    data/imports/inbox/       — arrived, not yet validated
    data/imports/accepted/    — validated, in use
    data/imports/rejected/    — failed validation, kept for inspection

The imports root is passed explicitly by the caller (a `Path`), not
hardcoded here relative to this source file — this package makes no
assumption about repo layout or how it is installed.

Only `manual_csv` (M0.28's `ohlcv_v1` schema) is implemented this pass;
`manual_json`/`manual_parquet` are named by the spec but not given a
schema to implement against yet.
"""

INBOX_DIRNAME = "inbox"
ACCEPTED_DIRNAME = "accepted"
REJECTED_DIRNAME = "rejected"
