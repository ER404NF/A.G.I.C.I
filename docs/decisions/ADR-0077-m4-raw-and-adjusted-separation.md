# ADR-0077 --- M4: raw and corporate-action-adjusted prices are never mixed or overwritten

Status: Accepted (recorded by the foundation closeout, 2026-11-03, for a decision built earlier in M4)

Date: 2026-11-03

## Context

A split changes every earlier price; an adjusted series and a raw one answer different questions, and overwriting raw bars loses what the market actually printed.

## Source requirements

`spec/milestones/M04.md` (M4.150 names this ADR); `docs/evidence/M04-gate.md` rows: 'Raw and adjusted bars never collide'; 'Corporate-action adjustments never overwrite raw'.

## Decision

1. `adjustment_mode` is part of the key and of every read and coverage filter, so a raw and an adjusted bar for the same time are different rows.
2. Adjusted series are derived and labeled; raw bars are immutable apart from provider revisions.
3. The drawing tools store a price basis (M7.57) so a drawing can say which it was made on.

## Alternatives considered

* Adjust in place: irreversible.
* One series with a flag: easy to misread.

## Consequences

Corporate-action ingestion and the adjusted-series builder do not exist yet (CLOSEOUT 04-06); the separation is in the schema so they can be added without a migration of raw data.

## Security/risk impact

None.

## Migration/rollback

No schema or behavior change is made by this record.

## Revisit trigger

The first corporate-action source.

## Verification sources

`marketdata/models.py`; the store and query tests; M04-gate Canonical data rows.
