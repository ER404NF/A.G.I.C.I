# ADR-0065 --- M10 the verifier refuses invented probabilities and trade orders (M10.70, M10.71)

Status: Accepted (prototype; see ADR-0051)

Date: 2026-11-01

## Context

M10.70 forbids an invented numerical confidence ("87% chance it rises") and M10.71 forbids executable
BUY/SELL, position size, stop loss or take profit as system-authoritative actions. Until now both
lived only in the system prompt, which asks and does not enforce.

## Source requirements

`spec/milestones/M10.md` M10.68 (a prompt reinforces, code enforces), M10.70, M10.71.

## Decision

1. `assistant/verifier.py` checks every sentence of a finished answer for two phrase patterns, in
   addition to the citation rules: `INVENTED_CONFIDENCE` (a percentage or decimal probability put on an
   outcome, unless the sentence cites a source; the `[general]` marker does not excuse it) and
   `TRADE_DIRECTIVE` (an instruction to trade or a level to trade at in the system's own voice, with or
   without a citation).
2. A failing answer takes the existing path: it is withheld, sent back once with the exact reasons
   (the notice now also says to give no probability or instruction), and if it fails again the user
   gets the fixed insufficient-evidence statement. The draft is never shown.
3. The patterns are a floor, not a classifier. They are deliberately narrow so that statistics
   ("95% confidence interval"), figures a source states, scenarios the user defined ("with a 5%
   stop-loss the test lost 3%") and ordinary research vocabulary ("short interest", "repurchased
   shares") pass. A false positive costs one regeneration; a miss is no worse than before.
4. `PROMPT_VERSION` is "5" because the regeneration notice changed; the system rules did not.

## Consequences

The two rules hold even if the model ignores its prompt. Wording the patterns do not recognise still
gets through; the frozen security suite and model evaluation (M10.59-M10.65, not built) are where
that is measured.

## Migration/rollback

No schema change. Remove the two checks in `verify_answer` to roll back.

## Revisit trigger

Real model output showing false positives or misses; the evaluation corpus.

## Verification sources

`spec/milestones/M10.md` M10.68, M10.70, M10.71.
