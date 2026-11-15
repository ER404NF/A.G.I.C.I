# Runbook: an XBRL concept has no mapping

The normalizer maps a filer's XBRL concepts to a small canonical dictionary (ADR-0024). Most concepts
in a company's facts are deliberately not in it. This is how to see which ones, and how to decide.

## 1. List what is left out

```bash
uv run trading-platform fundamentals review --cik 320193
```

The queue is read-only (nothing is stored). `UNMAPPED_CONCEPT` lines are standard concepts with no
rule; `NEW_CUSTOM_CONCEPT` lines are issuer-defined tags. Biggest first, with the filer's own label and
a few `accession period` examples to open first. A real filer has hundreds of unmapped concepts; use
`--top` to see more or fewer per kind, or `--json` for everything.

## 2. Decide for each

* **Not needed for fundamentals** (an obscure disclosure, a footnote amount): leave it. Being listed is
  not a defect, and nothing is lost: the raw fact is stored untouched.
* **Needed** (a metric you want in the dictionary): follow `adding-a-canonical-financial-metric.md`.
  Several concepts can map to one metric; a lower priority number wins.
* **Custom tags** are never matched to a standard metric on their own (they are the issuer's own
  definition). If one clearly means a standard metric for that issuer, it needs a deliberate rule,
  reviewed by a person, and a version bump. Do not map one by label similarity.

## 3. After a mapping change

Bump `MAPPING_VERSION`, run the tests, then `fundamentals normalize --all`. Readers switch to the new
reading when its run is recorded and the old one stays for audit (`normalization-reprocessing.md`).

## What the queue does not show

Segment (dimensioned) facts are excluded on purpose and are not listed; reconciliation failures are not
run by the normalizer; there is no comparison between mapping versions yet.
