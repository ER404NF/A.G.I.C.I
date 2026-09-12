# AI_POLICY

## Authority boundary

The LLM may: - research public sources; - summarize and cite evidence; -
use approved read/research tools; - propose strategy candidates; -
produce schema-constrained drafts.

The LLM may not: - authorize risk; - directly submit broker orders; -
activate LIVE; - mutate risk limits; - retrieve secrets; - bypass the
deterministic strategy compiler; - treat its own confidence as a
probability of profit.

## Required pipeline

``` text
LLM output
→ parser
→ application schema validation
→ policy/tool gateway
→ deterministic subsystem
```

Strategy research must become a typed strategy candidate/draft and then
cross the deterministic compiler/backtest/risk gates.

## Provider

NVIDIA is the initial prototyping path. Model/endpoints are mutable and
must be reverified. The last frozen research replaced deprecated older
Nano assumptions with Nemotron 3.5 Lightning 30B A3B as the first
evaluation candidate, not as a guaranteed final winner.

Model promotion requires project-specific evals, not parameter count or
vendor marketing.
