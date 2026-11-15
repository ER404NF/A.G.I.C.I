# ADR-0061 --- M10 the context budget in every request (M10.30-M10.32)

Status: Accepted (prototype; see ADR-0051)

Date: 2026-10-20

## Context

M10.31 says the model's advertised window is not the application's budget: a turn has a class
(`FAST_ANALYSIS` 24k, `DEEP_ANALYSIS` 96k, `FILING_COMPARE` 128k input tokens) and the application stays
inside it. M10.32 says to estimate the system text, conversation, workspace, evidence, tool schemas and the
room reserved for the answer before every call, and, if over, to drop low-ranked evidence, summarize prior
conversation, or ask the user to narrow the scope, "never truncating citation identifiers away from
evidence". Until now the orchestrator sent whatever it had gathered; a few large tool results or a long
conversation could exceed what the model accepts, and the provider's error would have been the first the
user heard of it.

## Source requirements

`spec/milestones/M10.md` M10.30-M10.32, M10.105 (`CONTEXT_TOO_LARGE`), M10.36-M10.39.

## Decision

1. **A budget class per turn.** `TurnRequest.budget_class` (default `FAST_ANALYSIS`, validated against the
   known classes) selects the budget; `Orchestrator.budgets` holds the numbers (tests shrink them).
2. **Before every request** (the first and each after a tool round) the orchestrator calls
   `context.fit`: it estimates the whole request, with the tool declarations actually offered and the
   room kept for the answer, and shrinks it in a fixed order: the OLDEST conversation first; then the
   OLDEST tool results, each replaced by a stub that names its tool and says it was left out
   (`omitted_for_budget`); the message stays because every tool call needs its answer. A result is
   replaced whole, never cut in the middle (a half result is a partial claim that looks whole).
3. **The latest round's results are never replaced.** They are what the model has just asked for and must
   answer from; a stub there would send it back to ask again. If the request still does not fit, the turn
   ends with `AI_CONTEXT_TOO_LARGE` and a message that asks the user to narrow the question (a shorter
   range, one instrument, fewer items), before any request is made that cannot work.
4. **What is left out cannot be cited.** The evidence ids that only a replaced result carried are
   withdrawn from the ledger, so the verifier rejects an answer that cites them like any unknown id; an id
   a later result still shows stays valid. Ids are never reused, so a withdrawn id cannot come to stand
   for something else.
5. **The user is told.** A request that had to be shrunk yields the warning `AI_CONTEXT_TRIMMED`; the run
   record keeps how many conversation messages and tool results were left out.
6. **The estimate has no tokenizer.** It counts three characters a token, which is pessimistic for prose
   and about right for JSON of numbers; a real tokenizer for the chosen model can replace
   `estimate_tokens` without touching anything else. This is stated as an estimate, not a measurement.
7. **Not built:** summarising earlier conversation with provenance, compressing tabular context, and
   ranking evidence (M10.32 lists these as options); the first version drops rather than summarises, so
   nothing is ever paraphrased by the application.

## Alternatives considered

* Replacing the newest results first or cutting a result to fit. Rejected: the newest is the evidence for
  the current question, and a cut result misleads.
* Dropping the question's own conversation last. Rejected: the oldest turns are the least related to this
  question.
* Letting the provider reject an over-long request. Rejected: the error is late, vendor-specific and
  tells the user nothing they can act on.

## Consequences

A long conversation or a large result degrades the answer in a visible, recorded way instead of failing at
the provider; a question that genuinely needs more than a request can carry is told to narrow. A model
that sees a stub can no longer cite its evidence, so a conclusion the application dropped cannot return as
a claim.

## Security/risk impact

None new: the stub is application text, and the ledger only ever loses ids.

## Migration/rollback

No schema change. Raising the budgets or removing the `fit` call restores the previous behaviour.

## Revisit trigger

A tokenizer for the chosen model is available; summarisation or evidence ranking is built; the first live
model call shows the real window and the real cost of a request.

## Verification sources

`spec/milestones/M10.md` M10.30-M10.32, M10.105.
