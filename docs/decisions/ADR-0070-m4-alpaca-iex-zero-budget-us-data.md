# ADR-0070 --- M4: U.S. equities and ETFs come from Alpaca's free Basic (IEX) plan

Status: Accepted (recorded by the foundation closeout, 2026-11-03, for a decision built earlier in M4)

Date: 2026-11-03

## Context

The project has no market-data budget. U.S. equity bars and quotes therefore come from Alpaca's free Basic plan, which carries IEX-only data, a small symbol budget and a restricted newest window.

## Source requirements

`spec/milestones/M04.md` (M4.150 names this ADR); `docs/evidence/M04-gate.md` rows: 'Alpaca limitations machine-readable'; 'U.S. equities/ETFs work through Alpaca Basic IEX'.

## Decision

1. The Alpaca limits are data, not prose: `marketdata/providers/limits.py` (`ALPACA_BASIC_IEX`: IEX-only, 30 symbols, history since 2016, 200 requests a minute, newest 15 minutes withheld) is exposed by `GET /api/v1/market-data/sources` (the chart page shows the server-chosen source as text).
2. The quality class says what the data is (not consolidated SIP); a gap that ends inside the withheld window is `WAITING_PROVIDER_WINDOW`, never filled.
3. Every number in `limits.py` is an assumption from the specification until an adapter has met the real plan; no adapter exists yet (CLOSEOUT 04-01), so none is verified.

## Alternatives considered

* Pay for the SIP feed: outside the zero budget.
* Use Yahoo as the primary source: unofficial (ADR-0071).

## Consequences

Charts of U.S. equities show IEX-only volume and prices. The limits file is the one place to correct once the adapter meets the real plan.

## Security/risk impact

No credential is stored in the repository; Alpaca keys are owner-supplied files (OWNER-ACTIONS 2).

## Migration/rollback

No schema or behavior change is made by this record.

## Revisit trigger

The first real Alpaca response; a plan change.

## Verification sources

`providers/limits.py`; `tests/unit/marketdata/test_provider_contracts.py`; the sources route test.
