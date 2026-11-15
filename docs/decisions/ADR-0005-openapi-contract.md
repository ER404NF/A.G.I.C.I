# ADR-0005 --- OpenAPI generated TypeScript contract

Status: Accepted

Date: 2026-09-13

## Context

The frontend (`apps/web`) and backend (`apps/api`) are separate
deployables communicating over HTTP. M1 needs a way to keep the
frontend's request/response types in sync with the backend's actual
API surface without hand-maintained, silently-drifting duplicate type
definitions.

## Source requirements

`spec/milestones/M01.md` M1.11 (OpenAPI as frontend/backend contract),
M1.11.1 (required generation flow), M1.11.2 (contract drift test),
M1.49 (ADR-0005).

## Decision

FastAPI's auto-generated OpenAPI schema (already exposed by every
`create_app()`-built app, M1.5.3) is the single source of truth for
the frontend's HTTP types. `openapi-typescript` generates
`apps/web/src/api/schema.d.ts` from it; `openapi-fetch` is the small,
typed request client that consumes those generated types. A
`pnpm api:generate` script performs both the backend export
(`uv run python -m trading_platform.cli export-openapi ...`) and the
frontend generation step.

## Alternatives considered

- **Hand-written TypeScript interfaces** mirroring the backend's
  Pydantic models — rejected: nothing enforces they stay in sync;
  drift is silent until a runtime type mismatch surfaces in the
  browser.
- **GraphQL** — rejected: introduces a second query language and a
  schema-stitching layer with no clear benefit for a single-consumer
  (one frontend) REST-shaped API; adds infrastructure a $0/month,
  single-developer prototype doesn't need.
- **tRPC** (or similar same-language RPC) — rejected: requires a
  TypeScript/JavaScript backend to share types directly; incompatible
  with the already-committed Python/FastAPI backend (M1.2 fixed
  technology baseline).

## Consequences

`apps/web/src/api/schema.d.ts` becomes a generated file — the M1.3
repository layout explicitly marks it "generated; never hand edit."
M1.11.2 requires a CI/local contract-drift test: regenerating the
schema from the live backend and diffing against the committed file,
failing the build if a backend change wasn't followed by
regeneration. Both halves of the generation flow are now built and
verified: `cli.py`'s `export-openapi` command (M1.47/M1.48) and its
`scripts/export-openapi.{sh,ps1}` wrappers write a real, valid OpenAPI
3.1 schema file, and the combined `pnpm api:generate`
(`scripts/api-generate.mjs`) runs the full backend-export +
`openapi-typescript` pipeline end to end against the live backend,
producing a real, non-placeholder `schema.d.ts`. The drift test itself
is also built and verified in both directions
(`scripts/check-api-contract-drift.mjs`, M1.11.2). The check is wired into `integration.yml` (the M1.28.2 step list puts it
there) and into the local `scripts/check.{sh,ps1}`.

## Security/risk impact

None directly — this is a development-time contract-generation
concern, not a runtime security boundary. A stale, un-regenerated
contract is a correctness/DX risk (the frontend silently trusting
outdated types), not a security one; M1.11.2's drift check exists
specifically to catch that before it reaches users.

## Migration/rollback

None — regenerate `schema.d.ts` whenever the backend's OpenAPI schema
changes; there is no stateful migration involved.

## Revisit trigger

If a second, non-TypeScript frontend consumer needs the API contract,
or if `openapi-typescript`/`openapi-fetch` stop being maintained and no
suitable replacement exists.

## Verification sources

`spec/milestones/M01.md` M1.11, M1.11.1, M1.11.2;
openapi-ts.dev/introduction; openapi-ts.dev/openapi-fetch.
