# ACCEPTANCE

## Global acceptance model

Every task/milestone must produce evidence for: - build/compile
success; - unit tests; - contract/schema tests; - integration tests
where applicable; - failure-path tests; - security/risk checks; -
deterministic/reproducible outputs where applicable; -
documentation/traceability updates.

## LIVE gate

LIVE remains disabled until M16/M17 evidence explicitly authorizes it.
Paper/backtest success alone does not authorize LIVE.

## Broker/execution hard checks

-   duplicate broker orders under retry tests = 0;
-   orders submitted while kill is active = 0;
-   orders submitted before reconciliation = 0;
-   blind retries of ambiguous submissions = 0;
-   PAPER/LIVE credential crossover = 0;
-   unsupported order type submitted = 0.

Use milestone-specific acceptance sections as the authoritative detailed
gates.
