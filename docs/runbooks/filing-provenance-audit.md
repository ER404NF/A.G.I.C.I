# Runbook: auditing where a fundamentals number came from

Use this when a figure looks wrong, or before relying on one. Every served value can be walked back
to the bytes that were fetched. Nothing here changes data.

## 1. Start from the number

In the UI, click the value: the dialog shows the exact stored value, the source tag (the XBRL
concept), the period, the form, the accession and a link to the filing. Over the API the same is in
the point's `source` block (`GET /api/v1/issuers/{id}/metrics/{metric}`), plus `source_fact_ids`.

A value marked **derived** has no source tag of its own: it was computed here from the facts in
`source_fact_ids` (or `input_fact_ids` for a TTM). Audit each input the same way.

## 2. From the normalized fact to the raw fact

```sql
SELECT n.canonical_metric, n.value, n.mapping_version, n.status, n.value_origin, n.source_fact_ids,
       f.accession, f.form
FROM normalized_financial_facts n
JOIN regulatory_filings f ON f.filing_id = n.filing_id
WHERE n.issuer_id = '<issuer id>' AND n.canonical_metric = 'revenue'
ORDER BY n.period_end, n.knowledge_start;
```

Compare `value` with the raw fact, which is exactly as the regulator reported it:

```sql
SELECT taxonomy, concept, value_decimal, unit, start_date, end_date, instant_date,
       fiscal_year, fiscal_period, form, raw_artifact_id
FROM raw_financial_facts
WHERE source_fact_id = '<an id from source_fact_ids>';
```

A canonical value differs from the raw one only by the sign rule in ADR-0020 (capital expenditure is
stored negative); nothing else is applied to it.

## 3. From the raw fact to the stored bytes

```sql
SELECT source_url, retrieved_at, sha256, byte_length, storage_path, parser_status, parser_version
FROM raw_artifacts WHERE artifact_id = '<raw_artifact_id>';
```

The file is `<DATA_ROOT>/raw/sec/<storage_path>`. Check it has not changed: its SHA-256 must equal
`sha256`.

```bash
sha256sum "$DATA_ROOT/raw/sec/<storage_path>"
```

A `source_url` starting `bulk-archive:` means it came from a ZIP somebody imported; the ZIP name and
member are in the URL.

## 4. What to conclude

* Raw value equals the filing: the pipeline is faithful. If the number is still surprising, the
  question is about the filing or about the period (see ADR-0026: quarter, year-to-date, derived).
* Raw value differs from the stored bytes: the parser is wrong. The bytes are the evidence; fix the
  parser and rerun (`normalization-reprocessing.md`).
* The stored bytes differ from `sha256`: the file was altered or damaged after it was stored. Treat
  every artifact from that run as suspect and re-import from a fresh download.
* The mapping looks wrong (a concept mapped to the wrong metric): that is a mapping change, with a
  version bump (`adding-a-canonical-financial-metric.md`, ADR-0024).

## Not covered

Comparing against the filing document itself (Inline XBRL parsing is not built, ADR-0021): to check a
number against the document, open the source link from the dialog.
