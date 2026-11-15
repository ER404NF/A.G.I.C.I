# ADR-0072 --- M4: ECB and Treasury rates are reference observations, not bars or quotes

Status: Accepted (recorded by the foundation closeout, 2026-11-03, for a decision built earlier in M4)

Date: 2026-11-03

## Context

The ECB publishes euro foreign-exchange reference rates and the Treasury publishes par yield curve rates, both once a day, for information. Storing them as tradable bars would invent open/high/low/volume and invite their use as prices.

## Source requirements

`spec/milestones/M04.md` (M4.150 names this ADR); `docs/evidence/M04-gate.md` rows: 'ECB rates are reference observations, not FX quotes'; 'Treasury rates are reference observations, not bond prices'.

## Decision

1. They live in `reference_series` / `observations` tables with a publisher date and a value, not in the bar store.
2. Their policy rule is `OFFICIAL_REFERENCE` with the `REFERENCE_ANALYSIS` purpose only: no chart-price or execution purpose.
3. `marketdata/reference_fetch.py` fetches the real sources; a rerun stores nothing new (live-verified: 13 tenors x 195 days = 2535 observations).

## Alternatives considered

* Fake daily OHLC bars from one number: fabricates data.

## Consequences

Reference series are charted as lines with their provenance (M5.119-M5.122), never as candles.

## Security/risk impact

None beyond the purpose limits above.

## Migration/rollback

No schema or behavior change is made by this record.

## Revisit trigger

A source that publishes intraday reference values.

## Verification sources

`marketdata/reference_fetch.py`; `tests/integration/test_marketdata_*`; M04-gate Sources rows.
