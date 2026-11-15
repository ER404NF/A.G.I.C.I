# ADR-0071 --- M4: Borsa Istanbul data is manual or unofficial, and never presented as exchange data

Status: Accepted (recorded by the foundation closeout, 2026-11-03, for a decision built earlier in M4)

Date: 2026-11-03

## Context

Borsa Istanbul sells its data and offers no free feed the project may scrape (M0.23). The two realistic routes are a person's own import and Yahoo through yfinance.

## Source requirements

`spec/milestones/M04.md` (M4.150 names this ADR); `docs/evidence/M04-gate.md` rows: 'BIST policy: official delayed/manual vs unofficial'; 'yfinance never labeled official'.

## Decision

1. `borsa_istanbul_import` is quality `OFFICIAL_DELAYED_MANUAL`: the data is the exchange's, supplied by a person, delayed.
2. `yahoo_yfinance` is `UNOFFICIAL_PERSONAL`, disabled by default, local deployment only; the PUBLIC deployment mode refuses it, and `SOURCE_LIMITS.official` is false.
3. The quality is a property of the rule, not of a label a caller can choose.

## Alternatives considered

* Scrape borsaistanbul.com: excluded by M0.23.
* Treat Yahoo as official: false and risky.

## Consequences

A BIST chart can say "research data - delayed/unofficial" truthfully. The bars importer for the manual route is not built (CLOSEOUT 04-10).

## Security/risk impact

A personal fallback can never reach an execution path (purpose rules in `policy.py`).

## Migration/rollback

No schema or behavior change is made by this record.

## Revisit trigger

A licensed Borsa Istanbul feed; Yahoo changing its terms.

## Verification sources

`marketdata/providers/policy.py`; `tests/unit/marketdata/test_provider_contracts.py`; ADR-0067 for the yfinance client.
