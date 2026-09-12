# CONTRACTS

This file is the cross-cutting contract index. Exact field-level
definitions remain authoritative in the milestone files until they are
materialized into code schemas.

## Canonical contract families

### Market/data

-   Instrument
-   OHLCV / Candle
-   Quote
-   corporate action
-   provider/freshness metadata
-   filing
-   fundamental fact
-   macro observation
-   news/event

### Chart/workstation

-   watchlist/workspace
-   indicator configuration
-   drawing/annotation
-   Fibonacci object

### AI/research

-   research finding
-   strategy candidate
-   strategy-spec draft
-   tool-call request/result
-   provenance/citation record

### Strategy/backtest

-   StrategySpec
-   compiled strategy artifact
-   signal
-   dataset manifest
-   backtest run/result
-   validation report

### Risk/execution

-   OrderIntent
-   RiskAuthorization
-   canonical broker order
-   execution event
-   position/account snapshot
-   broker capability/health

## Contract rule

Do not invent a field merely because it is convenient. Before
implementing a schema: 1. locate the definition in the active milestone;
2. locate later authoritative corrections/addenda; 3. assign a stable
contract ID; 4. implement validation; 5. add serialization and contract
tests; 6. update `TRACEABILITY.md`.

Provider-specific fields belong in adapter metadata unless the canonical
model genuinely requires them.
