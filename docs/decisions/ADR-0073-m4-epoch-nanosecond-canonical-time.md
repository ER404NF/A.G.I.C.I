# ADR-0073 --- M4: time is stored as exact epoch nanoseconds, in three separate clocks

Status: Accepted (recorded by the foundation closeout, 2026-11-03, for a decision built earlier in M4)

Date: 2026-11-03

## Context

Provider timestamps arrive in several formats and zones; JavaScript numbers lose integers above 2^53, and a bar's event time, the time the system received it and the time it normalized it are different facts that point-in-time work needs apart.

## Source requirements

`spec/milestones/M04.md` (M4.150 names this ADR); `docs/evidence/M04-gate.md` rows: 'Event / receive / normalization time separate'; 'Nanosecond time preserved exactly'.

## Decision

1. Every row carries three integer-nanosecond clocks (`event`, `receive`, `normalization`), validated in `marketdata/models.py`.
2. Parquet stores int64 nanoseconds; JSON carries them as decimal STRINGS, and prices as decimal strings, so nothing is rounded in transit.
3. Display time zones are applied to labels only (M5.164), never to stored values.

## Alternatives considered

* Floating-point seconds or milliseconds: loses precision and the sub-second ordering.
* One timestamp: hides the delay between an event and our knowledge of it.

## Consequences

Every consumer converts at the edge (`bar-to-lwc.ts`); an indicator or chart never sees a rounded time.

## Security/risk impact

None.

## Migration/rollback

No schema or behavior change is made by this record.

## Revisit trigger

A provider with a resolution finer than a nanosecond (none exists).

## Verification sources

`marketdata/models.py`; `apps/web/src/features/chart/chart-engine/chart-time.ts`; M04-gate Canonical data rows.
