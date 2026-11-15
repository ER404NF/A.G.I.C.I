# Runbook: an ambiguous fact

A fact is AMBIGUOUS when one filing gives two different values for the same metric, unit and period
(for example two concepts mapped to one metric that disagree). The normalizer picks neither: the
fact is stored with no value, a `DUPLICATE_CONTEXT` flag, and the ids of the competing raw facts
(ADR-0024). It is never served as a number.

## 1. Find them

```bash
uv run trading-platform fundamentals review --cik 320193
```

`AMBIGUOUS_CANDIDATE` lines are named by canonical metric, with the accession and period to look at.

## 2. Look at the competing values

```sql
SELECT n.canonical_metric, n.period_start, n.period_end, n.instant_date, n.source_fact_ids, f.accession
FROM normalized_financial_facts n JOIN regulatory_filings f ON f.filing_id = n.filing_id
WHERE n.status = 'AMBIGUOUS' AND n.issuer_id = '<issuer id>';

SELECT taxonomy, concept, value_decimal, unit, dimensions, context_id
FROM raw_financial_facts WHERE source_fact_id IN ('<ids from source_fact_ids>');
```

## 3. Decide

* **Two concepts that should not both map** (one is a broader total): change the rules so the right
  one wins by priority (`adding-a-canonical-financial-metric.md`, ADR-0024), bump the version, rerun.
* **A genuine disagreement in the filing**: nothing to fix here. The metric has no value for that
  period in that filing; an adjacent filing may carry a clean comparative, and the period still reads
  correctly from it.
* **A restatement**: not the same thing. A later filing with a different value is a new version of the
  fact (ADR-0025), not an ambiguity.

Never edit a stored value to resolve one: the filed numbers are the evidence (ADR-0021).
