# Data boundaries

Source: `spec/milestones/M00.md` M0.0 ("Why this milestone exists"),
`spec/ARCHITECTURE.md` (core boundary 1/2), `spec/milestones/M01.md` M1.3
(Repository rule).

## The rule

```text
NO FEATURE MAY DIRECTLY CALL A THIRD-PARTY DATA SOURCE.

Feature code
    ↓
Canonical internal service
    ↓
Provider adapter selected from Source Registry
    ↓
External source
```

This system combines many asset classes and data types — US/Turkish
equities, FX, crypto, fundamentals, filings, macro data, and news — from a
long tail of external providers, each with its own quirks, quotas, and
licensing terms. If feature code called those providers directly, every
feature would silently depend on vendor-specific behavior, and swapping,
degrading, or losing a provider would ripple through the whole codebase.

## Where this lives in the repository

Per `spec/milestones/M01.md` M1.3 (repository layout, exact target):

- `apps/api/src/trading_platform/data_sources/` — the only place allowed to
  hold M0 canonical contracts (`contracts.py`), the provider registry
  (`registry.py`), and the registry config loader (`config_loader.py`).
- `config/data_sources.yaml` — the machine-readable provider registry
  (M0.4).
- Everything else in `apps/api/src/trading_platform/` (feature modules) may
  depend on `core`, `db`, and explicit service interfaces, but **may not
  import provider SDKs directly** (M1.3, Repository rule).

## Consequences

- Providers are replaceable without touching feature code.
- A provider outage or quota exhaustion degrades explicitly
  (`DATA_SOURCE_DEGRADED`, M0.29) instead of silently falling back to an
  unofficial/undocumented source.
- Every canonical record carries provenance (source, trust class,
  retrieval time) so the rest of the platform — including AI components —
  can always answer "where did this number come from?" (M0.41).
