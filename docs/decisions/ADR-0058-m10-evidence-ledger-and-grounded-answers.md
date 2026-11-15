# ADR-0058 --- M10 evidence ledger, citation verifier and grounded answers (M10.36-M10.40)

Status: Accepted (prototype; see ADR-0051)

Date: 2026-10-20

## Context

M10.36-M10.37 require citations whose URLs, publishers and times come from an evidence ledger the
application keeps, never from the model, with opaque ids (`[E1]`) in the model's context and a
post-processor that maps them. M10.38-M10.39 require every market-specific claim to cite project data
and a verifier that checks ids exist, belong to the request, satisfy `as_of` and were actually in the
model's context, with one regeneration or an explicit insufficient-evidence state; M10.40 fixes the
wording of that state and forbids using model memory for current prices, filings or news. The tools
(ADR-0054..0057) return structured results already carrying stable M9/M8/M6/M7 identifiers.

## Source requirements

`spec/milestones/M10.md` M10.23, M10.28-M10.29, M10.35-M10.42, M10.46.

## Decision

1. **A per-run ledger issues the ids.** As each tool result is shown to the model, every citable thing
   in it is given the next id (`E1`, `E2` ...) written into the result beside it as `"cite": "E7"`. The
   ledger row keeps what the id stands for (tool, call, source type and object id, title, publisher,
   document URL, locator, published and first-observed times) and a SHA-256 of the cited object exactly
   as it was shown. The same object seen again keeps its first id. Tagging is atomic: a result that
   cannot be tagged leaves the ledger unchanged, so an id the model was never shown is never valid. The
   ledger records what was SHOWN, so "the cited source was in the model's context" is a lookup, and
   because it is per run, evidence cannot carry from one run to another.
2. **Each tool says what in its result is citable** (`assistant/tools/citable.py`): the whole bars
   range, each indicator series, the chart snapshot and workspace, the instrument profile, each drawing
   (at the version shown), each reported figure (`fact:<id>`) and trailing-twelve-month window, each
   filing, each news event and item (their M9 evidence ids) and each calendar entry. Titles, publishers
   and URLs are taken only from fields the tool already cleaned and fenced. A test holds the extractors
   to exactly the registry's tools. `get_fundamentals` now returns each value's `fact_id` for this.
3. **Citations are built from the ledger** (`verifier.Citation`: citation id `C1..`, evidence id, source
   type and object id, URL, locator, title, publisher, published, first observed), in order of first
   use in the answer. The model never writes a URL or a source name that is used.
4. **The verifier is deterministic and conservative** (`assistant/verifier.py`). It rejects an `[E#]` the
   ledger never issued (`UNKNOWN_CITATION`), a cited source published or first observed after `as_of`
   (`AFTER_AS_OF`, a second lock behind the tools' own refusal), and any sentence that states a
   number, price, percentage or amount (a digit) without a citation or the marker `[general]`
   (`UNCITED_CLAIM`; M10.38 lets general explanations be marked). A marker written after a full stop
   belongs to the sentence before it; a list number or bullet is not a sentence. **Limits, stated:** a
   factual claim with no number cannot be detected deterministically, and an answer that cites a real
   source for something that source does not say passes; NeMo fact-checking (M10.41) is the optional
   second layer and does not replace this one.
5. **Grounded orchestration (on by default).** The text of an answer is held back until it has been
   verified, so nothing later withdrawn is ever shown (streaming of the answer to the browser therefore
   arrives as one piece after the check; progress is shown through the tool events). A failing answer
   is sent back ONCE with an application notice naming each problem, tools still available; a second
   failure is replaced by `"I don't have enough verified project data to answer that."` plus an offer to
   look up a specific instrument, range, filing or news item, with a `AI_ANSWER_UNVERIFIED` warning
   first. The run is COMPLETED either way; its record keeps the evidence, the citations, the number of
   regenerations, whether evidence was insufficient and every rejected draft. `MessageCompleted` carries
   the citations and the insufficient-evidence flag. Grounding can be switched off for tests of the
   loop (`require_grounding=False`); the ledger is kept regardless.
6. **Prompt version 2** teaches the contract: the `cite` id, `[E3]` after every statement of a figure,
   only ids that were given, no ids, sources or links of the model's own, and `[general]` for general
   knowledge.
7. **A tagging bug makes the assistant less able, never less honest.** A result whose shape surprises
   its extractor is shown untagged and logged; with nothing to cite, a figure in the answer fails
   verification.
8. **Not built here:** persistence of conversations and evidence bundles (M10.43-M10.45: the run
   record holds them for now), the UI rendering of citations, token budgets and context assembly
   (M10.28, M10.31-M10.32), the analysis-plan schema and guided generation (M10.33-M10.34), NeMo rails.

## Alternatives considered

* Letting the model emit structured claims with evidence ids (as M9's `check_citations` expects).
  Rejected for the prose answer: it makes the answer a data structure the user does not read; inline
  markers keep the prose and can still be parsed. M9's checker stays for structured use.
* A semantic checker (entailment model) as the verifier. Rejected as the core: nondeterministic, costs
  a model call and can be argued with; deterministic structure first, semantic layers optional.
* Streaming the draft and retracting it. Rejected: a user may act on what they read before it is
  withdrawn.
* One id per tool result. Rejected: a claim should cite the filing or the news item it rests on, not
  a whole result.

## Consequences

An answer reaches the user only if every id it cites is a source that was shown in this run and
satisfies `as_of`, and no sentence states a number without one. The citation list the user sees is
what the tools returned. The cost is latency to first text (the whole answer is checked first) and
some false rejections (a number in a sentence that is common knowledge must be marked `[general]`).

## Security/risk impact

The model cannot cause a URL or a source to be displayed that a tool did not return. Prompt injection
in outside text can at most make the model write text; the text must still pass the verifier, and
anything the model cites is a ledger entry. A made-up or foreign evidence id is rejected.

## Migration/rollback

No schema change. `MessageCompleted`, `RunRecord` and `Orchestrator` gained fields with defaults;
`PROMPT_VERSION` is "2"; `require_grounding=False` restores the earlier streaming behaviour.

## Revisit trigger

Live use shows too many false rejections (then widen the exemptions or add a structured-claims mode); the
store keeps conversations (then persist the ledger with each answer); NeMo or another checker is
adopted as a second layer; the answer schema of M10.35 is implemented.

## Verification sources

`spec/milestones/M10.md` M10.36-M10.40;
`tests/unit/assistant/test_evidence_ledger.py` (the ledger and every tool's extractor),
`tests/unit/assistant/test_verifier.py` (markers, sentence splitting, each problem, the replay lock),
`tests/unit/assistant/test_orchestrator_grounding.py` (tagged results, held-back text, the one retry,
the fixed statement, replay refusal, fault tolerance, evidence kept on failure),
`tests/unit/assistant/test_prompts_and_runs.py` (the citation rules, the regeneration notice, the event
form), and one test per tool family on PostgreSQL that passes the tool's real result through the
ledger (`tests/integration/ledger_support.py`).
