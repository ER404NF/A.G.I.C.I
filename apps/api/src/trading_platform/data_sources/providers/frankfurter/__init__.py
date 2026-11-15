"""Frankfurter — open-source, no-key FX convenience fallback.

Source: spec/milestones/M00.md M0.16. An open-source, no-key
exchange-rate API backed by multiple central-bank providers. Because
this is an aggregator, the canonical record must retain provider/source
metadata (M0.16) — every observation this adapter produces is labelled
`source="frankfurter"`, never conflated with a direct `"ecb"` observation.

Use ECB directly (see `providers/ecb/`) for promotion-grade EUR
reference-rate history when feasible; Frankfurter is a convenience
fallback.

Note (task-packet gap): `spec/tasks/M00/` has no task packet for M0.16 at
all — same pattern as M0.12/M0.13/M0.14-main (see docs/evidence/M00.md).
Implemented anyway per AGENTS.md.

Reverification finding, 2026-09-13 (**the API has genuinely changed
shape from the frozen research**): `GET https://api.frankfurter.dev/v2/rates?base=usd`
returns a **flat JSON array** of `{"date", "base", "quote", "rate"}`
objects — one entry per currency, each with its own `date` (currencies
update on different lags) — not the classic `{"base","date","rates":{...}}`
object the spec's examples implied. `GET /v2/rate/{base}/{quote}` (and
with `?date=YYYY-MM-DD`) returns a single such object, confirmed live.
This is exactly the kind of drift `spec/sources/REVERIFY_QUEUE.json`
exists to catch, even though Frankfurter has no entry there.
"""
