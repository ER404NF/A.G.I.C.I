# ARCHITECTURE

**Authority:** source-derived from the frozen milestone specifications.
Read the active milestone for full detail.

## Baseline implementation topology

``` text
React/Vite SPA
      ↓ HTTP/OpenAPI
FastAPI application
      ↓
PostgreSQL 18
      ↑
PostgreSQL-backed worker/job table

External provider adapters
      ↓
canonical domain contracts
```

Local development uses Docker Compose. Kubernetes is explicitly deferred
by M01.

## Baseline toolchain frozen by M01 research

-   Python 3.13.x, pinned to a concrete patch by implementation.
-   React 19.2 SPA.
-   Vite 8.x.
-   TypeScript 5.9.x initially.
-   FastAPI 0.141.x baseline.
-   PostgreSQL 18.
-   psycopg 3 / SQLAlchemy PostgreSQL integration.
-   `uv` for Python dependency locking/sync.
-   `pnpm` workspace for frontend/package management.
-   Ruff for Python lint/format.
-   pytest for backend tests.
-   Vitest for frontend unit tests.

These are research-time selections. **Reverify mutable package versions
immediately before bootstrap**; do not upgrade across a major version
without an ADR.

## Core boundaries

1.  Provider-specific market/fundamental/news semantics terminate at
    adapters.
2.  Canonical contracts are provider-neutral.
3.  AI proposes/researches; deterministic code owns compilation, risk
    and execution authorization.
4.  PAPER and LIVE are separate environments and credentials.
5.  Point-in-time availability semantics are mandatory for historical
    evaluation.
6.  Broker submission is downstream of deterministic risk authorization.
7.  External mutable facts are reverified at implementation time.

For exact service boundaries and milestone-specific topology, use
`spec/milestones/Mxx.md`.
