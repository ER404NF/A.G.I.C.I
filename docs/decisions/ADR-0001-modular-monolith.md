# ADR-0001 --- Modular monolith

Status: Accepted

Date: 2026-09-13

## Context

M1's system needs an initial architecture for the API + worker + frontend
system. The candidates were a modular monolith or a microservices split
from day one.

## Source requirements

`spec/milestones/M01.md` M1.1.1, M1.49 (ADR-0001).

## Decision

Adopt a **modular monolith**: the API and worker are separate *processes*
but share the **same Python package** (`trading_platform`) and the same
domain/service modules — not separate codebases, no microservices yet.

## Alternatives considered

Microservices from the start — rejected. This is a one-developer,
one-user, zero-infrastructure-budget prototype; most future features
share the same security boundary and database. Microservices would add
service discovery, distributed tracing, deployment, network failure
handling, and secret distribution before those costs buy anything.

## Consequences

Modules must keep explicit internal interfaces so they can be extracted
into separate services later if warranted, without a full rewrite.

## Security/risk impact

None beyond what a monolith already implies (all modules share one
process boundary and one database — no cross-service auth to design yet).

## Migration/rollback

A module may be split out into its own service later once a measured
need exists (M1.1.1 explicitly frames this as deferred, not rejected).

## Revisit trigger

If a module needs independent deployment/scaling, a distinct security
boundary, or a separate release cadence from the rest of the
application — none of which apply to this one-user, zero-budget
prototype today.

## Verification sources

`spec/milestones/M01.md` M1.1.1.
