# Runbook: investigating a possible point-in-time leak

A leak is any answer to "what was known at T" that was influenced by something known only after T.
The API is built so a point-in-time read cannot do that (ADR-0025); use this when you suspect it did,
or when a backtest result looks too good.

## 1. Reproduce with the plainest read

Ask for the value as of a time, and the same thing for the latest:

```text
GET /api/v1/issuers/{id}/metrics/revenue?period=quarterly&as_of=2025-05-01T14:00:00Z
GET /api/v1/issuers/{id}/metrics/revenue?period=quarterly&knowledge_mode=latest
```

`as_of` alone means point in time. If both answers are identical for a period you know was restated
later, that is the symptom. If the point-in-time answer contains a `knowledge_end`, an accession, or
a `SUPERSEDED` status that belongs to a later filing, that is a bug in the read path: stop and report
it with the exact request.

## 2. Check what we knew, and when

```sql
SELECT source_filing_id, form_type, filed_date, accepted_at, first_observed_at,
       GREATEST(accepted_at, first_observed_at) AS knowable_from
FROM regulatory_filings WHERE issuer_id = '<issuer id>' ORDER BY filed_date;
```

A fact or event is knowable from `max(accepted_at, first_observed_at)`. If `knowable_from` is later
than you expected, `first_observed_at` is why: we only saw the filing then.

## 3. The two known reasons a read looks "too empty" or "too late"

* **Imported history.** A bulk import observes every filing at the import time, so past-date reads
  find nothing for it. This is the documented limit (ADR-0025, point 6), not a leak, and the import
  command says so every run. Do not backtest on imported history.
* **No acceptance time.** If the regulator gave none, only our first sight is used; the filing date
  is never substituted.

## 4. The one known reason a derived value may use old inputs

A derived quarter uses the earliest-known version of each operand, so a restated operand in a later
filing is not yet honoured in it (ADR-0025, point 7). That makes a derived value stale, not
look-ahead: it never uses information from the future.

## 5. Confirm the guard

The regression tests for this live in
`apps/api/tests/integration/test_fundamentals_api_postgres.py`: a read one second before a
restating filing must not show the restatement, its accession, its value, `SUPERSEDED`, an end of
life, or a confirmation, for metrics, TTM and events. Run them:

```bash
cd apps/api && uv run pytest -q tests/integration/test_fundamentals_api_postgres.py
```

If they pass and your read still leaks, the new case is not covered: write the test first, then fix.
