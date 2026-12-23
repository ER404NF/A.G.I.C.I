# Runbook: a KAP financial report did not parse as expected

This build stores a financial report's metadata, its HTML bodies per language and its attachments. It does **not**
read financial facts, currency or scale (ADR-0100), so "missing numbers" is expected, not a failure.

1. Find the disclosure: its `source_filing_id` is the KAP disclosure number.
2. `period_semantics` empty: the period label is one the parser does not know. The source label is kept in
   `fiscal_period`; add it to `_PERIODS` with a fixture.
3. `consolidation_scope = UNKNOWN`: same, with `_CONSOLIDATION`. Do not default to consolidated.
4. A document marked `REJECTED` is unsafe XML; `UNPARSED` is a PDF or other binary. Both originals are kept.
5. Never type numbers from a PDF into the facts tables.
