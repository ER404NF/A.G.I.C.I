# Metrics (M0.47)

Source: `spec/milestones/M00.md` M0.47 ("Expose at minimum"). **Instrumented** (closeout 00-07,
ADR-0066): `data_sources/metrics.py` holds the ten metrics below and renders them in the Prometheus
text format; the owner-only `GET /api/v1/meta/data-source-metrics` serves them. No new dependency:
a counter and a gauge are a dict and a lock.

Who records what: every REST adapter through `ProviderHttp` (requests, latency, rate-limit
remaining, errors, last success); the news collector (requests by source, items ingested,
duplicates, refused items); the market-data Coinbase provider (requests, errors); the provider
selector (`data_provider_fallback_total` when a DOWN provider is replaced). A label carries a
provider id, a status class or an error type from a closed list; never a URL, a query or a key.
The registry is per process: the API, the worker and the news collector each have their own.
`data_provider_freshness_seconds` has a recording method but no producer yet (listed in
`docs/evidence/CLOSEOUT.md` 00-07).

## Required metric names

```text
data_provider_requests_total{provider,status}
data_provider_latency_ms{provider}
data_provider_rate_limit_remaining{provider}
data_provider_errors_total{provider,error_type}
data_provider_last_success_timestamp{provider}
data_provider_freshness_seconds{provider,data_type}
data_provider_fallback_total{from,to}
data_ingest_records_total{provider,data_type}
data_validation_failures_total{provider,rule}
data_duplicate_records_total{provider,data_type}
```

## Prototype acceptance targets

```text
Provider adapter unit-test pass rate: 100%
Canonical-schema validation on accepted records: 100%
Secret leakage tests: 0 leaked secrets
Silent trust-tier fallback: 0 occurrences
Unlabeled source provenance: 0 accepted records
Known duplicate primary keys after normalization: 0
```

Latency targets are provider-dependent and are not promotion gates in M0.

## What's already measurable today, without a metrics library

Several of these targets can be (and have been) checked directly:

- **Provider adapter unit-test pass rate**: 100% — 237 tests pass as of
  this session (see `docs/evidence/M0-GO-NO-GO.md`).
- **Secret leakage**: 0 — verified via repo-wide grep for hardcoded
  credential patterns.
- **Silent trust-tier fallback**: 0 — `select_provider` (`registry.py`)
  never silently substitutes a different trust class; it raises
  `NoUsableProviderError` instead.
- **Unlabeled source provenance**: 0 — every canonical contract has a
  required `source` field; none default it.
