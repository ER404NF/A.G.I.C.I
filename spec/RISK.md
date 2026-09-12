# RISK

Risk authorization is deterministic and independent from the AI.

## Minimum gate concepts

-   instrument allowed;
-   quantity/notional limits;
-   portfolio/strategy exposure;
-   concentration;
-   daily loss/drawdown limits where configured;
-   order frequency/duplicate controls;
-   market/session policy;
-   broker health;
-   fresh risk authorization;
-   kill switch state.

## Execution invariant

For one authorized `OrderIntent`, broker orders must be **0 or 1**,
never "at least one."

Ambiguous submission outcomes enter reconciliation; they are not blindly
retried.

`cancel_all` and `flatten_positions` are separate operations.

A 70--75% win rate is not a LIVE promotion gate by itself. Evaluation
must account for payoff, costs, drawdown, tail risk, robustness and
paper-forward execution evidence.
