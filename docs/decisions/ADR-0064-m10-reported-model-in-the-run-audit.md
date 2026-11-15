# ADR-0064 --- M10 the run audit records the model the provider says answered (M10.57)

Status: Accepted (prototype; see ADR-0051)

Date: 2026-11-01

## Context

M10.57 asks that every run record the exact provider, model identifier, model/catalog revision where
available, API version, prompt version, tool registry version and retrieval version, because "hosted
endpoints can change" and a regression evaluation must run before a default changes. The run audit
(ADR-0062) already stores the provider, the model the application ASKED for, the prompt version and
the registry version and fingerprint. What it did not keep is what the provider SAID answered: the
OpenAI-compatible response carries a `model` field, and the application discarded it on the streamed
path (the only path the orchestrator uses), substituting the requested name.

## Source requirements

`spec/milestones/M10.md` M10.55 (no claim a model is "financially accurate" without evaluation), M10.56,
M10.57, M10.64.

## Decision

1. **Providers report the model they name.** `LLMResponse.reported_model` and `LLMChunk.model` are the
   `model` string of a response or stream event, or `None` when the provider gave none or a blank or
   non-text value. Nothing is inferred from the model's name (M10.56). `LLMResponse.model` keeps its
   meaning "the reported model, or the one asked for", so existing callers do not change.
2. **The stream assembler keeps the last name it was given** (every event of a stream normally carries
   it; the closing usage-only event is read too).
3. **The orchestrator records the distinct names it saw**, in order, in `RunRecord.reported_models`, and
   logs one warning per run when a name differs from the model asked for (`asked 'x', the provider
   reports 'y'`). It does not stop the run and does not tell the user: an endpoint may legitimately
   answer with a dated build of the name it was asked for, and refusing would be a guess.
4. **Persisted** as `ai_runs.reported_models` (JSONB array, default `[]`; migration `a1c3e5f70024`,
   round-tripped through downgrade and upgrade on the dev and e2e databases). An empty array means the
   provider never said, which is kept distinct from "it said the same name".
5. **The doctor gains a `model pinning` gate** that WARNs, never fails, when a stored run was answered
   by a model other than the one asked for, and otherwise counts the runs that report their model.
6. **Not done, on purpose:** a "catalog revision" and an "API version" are not recorded because the
   wire format used here has no field for them and none may be invented (AGENTS.md); the retrieval
   version stays null until retrieval exists. A fallback provider (M10.58) is still unbuilt.

## Alternatives considered

* Failing the run when the reported model differs. Rejected: that treats a harmless build suffix as an
  outage, and the spec's remedy is evaluation before changing the default, not refusal at run time.
* Storing only the first or last name. Rejected: a name that changes within one run is exactly the
  event worth seeing.

## Consequences

An audit row can show that the model behind a name changed, which is the input to the regression
evaluation M10.57 asks for. A provider that never reports a model leaves an empty list, and the doctor
counts how many runs did.

## Security/risk impact

The model name is provider-supplied text, stored as a JSON string and logged with `%r` formatting; it is
not shown to the user and is never used as a command, path or query.

## Migration/rollback

One additive column with a server default; downgrade drops it. Older rows read as `[]`.

## Revisit trigger

A provider that returns a catalog revision or API version in a documented field; the fallback provider
packet (M10.58); the first live use, when the real endpoint's `model` values are known.

## Verification sources

`spec/milestones/M10.md` M10.56, M10.57, M10.64.
