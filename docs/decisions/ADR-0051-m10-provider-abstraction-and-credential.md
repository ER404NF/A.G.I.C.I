# ADR-0051 --- M10 AI provider abstraction, wire format and the server-only credential

Status: Accepted (a prototype on mocked provider contracts; see "Revisit trigger")

Date: 2026-10-19

## Context

M10 is the in-product AI assistant (`spec/milestones/M10.md`). Its first sections fix the shape of
the model layer before any assistant behaviour exists: the model is replaceable (M10.1-M10.3), the
wire format is OpenAI-compatible Chat Completions with streaming and tools (M10.4), the credential
is server-only (M10.5), capabilities are configured or discovered and tested, never inferred from a
name (M10.56), a provider failure must degrade visibly and never switch vendor silently (M10.58),
and the model is an untrusted planner whose reasoning text is neither shown nor stored (M10.7,
M10.54). `REV-NVIDIA` (spec/sources/REVERIFY_QUEUE.json) says the free-endpoint, model and
tool-calling facts must be reverified before AI integration.

M10's task packets depend on the "M09 acceptance gate", and M9 is not closed (its remaining items
need owner decisions or an external contract that cannot be verified: SEC/BLS polling, KAP). The
coding order permits prototyping a later milestone when its upstream contracts are frozen or
mocked explicitly; the M9 events, evidence and news contracts are frozen, and the model provider
here is mocked. This ADR records that M10 is being built as a **prototype**, not as an accepted
milestone.

## Source requirements

`spec/milestones/M10.md` M10.1-M10.5, M10.7, M10.11, M10.54, M10.55-M10.58; `spec/SECURITY.md`
(no secrets in code, logs, prompts, fixtures; the AI never receives broker secrets or execution
authority; validate all externally supplied structured output); `spec/CODING_ORDER.md`.

## Reverification (REV-NVIDIA), 2026-10-19

Confirmed from NVIDIA's public API reference and independent documentation: the hosted base is
`https://integrate.api.nvidia.com/v1`; the chat route is `POST /v1/chat/completions` (OpenAI
Chat Completions compatible); authentication is an HTTP bearer token (the key has the form
`nvapi-...`); streaming works with `stream: true`. **Not confirmed, and therefore not assumed:**
that `nvidia/nemotron-3.5-lightning-30b-a3b` is currently served or marked as a free endpoint; that
this or any model supports tool calling; the free-endpoint terms and quotas; `GET /models` and
`/v1/responses` as documented routes (health uses `GET /models`, and an unexpected answer is
reported as DOWN or DEGRADED, never as OK). No live call has been made: there is no key. What each
model can do is therefore found by `probe_capabilities` (below) once a key exists.

## Decision

1. **A vendor-neutral contract.** `assistant/providers/base.py` defines `LLMProvider`
   (`chat`, `stream`, `health`, `list_capabilities`) and the plain data it moves. The model name is
   a value in every request, never a constant in domain code. A tool call's `arguments` stay the
   model's raw text until a strict validator parses them (M10.9, M10.11); the type has no field for
   the model's reasoning, so it cannot be shown or stored by accident (M10.54).
2. **One wire format, built and read strictly** (`openai_wire.py`). Only documented request fields
   are sent (nothing is added because "compatible servers accept it": no `stream_options`); a
   response that does not match the format is `PROVIDER_BAD_RESPONSE`, never repaired; reasoning
   fields are dropped at the edge.
3. **`NvidiaNimProvider`** speaks that format to a configured base URL with a configured model; the
   same class serves any OpenAI-compatible server, but only the configured provider is ever built
   (`factory.build_provider`). There is **no fallback chain**: a failure is reported
   (`PROVIDER_*` codes, `AI_ASSISTANT_DEGRADED` is the orchestrator's to raise), and switching
   vendor or model is the owner's configuration change (M10.58).
4. **Failures are a closed set of codes.** 401/403 AUTH; 404 NOT_FOUND; 400/422 REJECTED_REQUEST;
   3xx REDIRECTED; 429 RATE_LIMITED, 408 TIMEOUT and 502/503/504 UNAVAILABLE (transient); other
   statuses UNAVAILABLE (final); malformed bodies BAD_RESPONSE; a cut or unfinished stream
   STREAM_INTERRUPTED. Only transient failures are retried (a chat call has no side effects, so a
   repeat is safe): three attempts, exponential backoff, a `Retry-After` honoured up to the policy's
   ceiling. Nothing is retried mid-stream. Error messages never quote a response body, a prompt or a
   credential.
5. **The credential is server-only.** `NVIDIA_API_KEY` is a `SecretStr` in `Settings` (the one
   module allowed to read the environment), blank means "not configured" and is not an error at
   start-up. The provider holds it, sends it only in the `Authorization` header of its own requests,
   never on the shared HTTP client, never in a repr or an error, and never to another host:
   redirects are not followed. `redaction.redact` and `safe_headers` are the second line for any
   text about to be logged. The key is in no API response (tested through
   `GET /api/v1/meta/capabilities`), no `VITE_*` variable and no frontend source (tested), and
   `.env.example` carries it empty.
6. **Configuration** (`AiSettings`): `AI_PROVIDER` (`nvidia_nim`, or `fake` which is refused in
   production), `AI_MODEL` with optional `AI_MODEL_FAST` and `AI_MODEL_DEEP` defaulting to it
   (M10.55), `AI_BASE_URL` (https, or http only for a local server; no credentials or query),
   `AI_REQUEST_TIMEOUT_SECONDS` (default 120, the full-turn bound of M10.59, at most 600).
7. **Capabilities are tested.** `ModelCapabilities.checked_at` is None until a probe ran;
   `probe_capabilities` asks three small questions (a plain request, a stream, and a request that
   offers one tool and must get one valid call back for it), records only what it demonstrated, and
   says in `notes` what it did not probe (structured output, multimodal, reasoning controls). A
   declared capability is never believed over a failed probe. A missing or rejected credential
   raises (nothing can be tested without one); any other failure only fails the capability it hit.
8. **The scripted provider** (`providers/fake.py`) serves tests and a no-model development mode. With
   no script it answers one plainly labelled sentence, and it is refused in production.
9. **The HTTP-client boundary.** M1.32 rule 11 allows only provider adapters to import an HTTP
   client. The AI provider is one: `assistant/providers/nvidia_nim.py` (and `factory.py`, which types
   the client it is given) are listed in the boundary test by exact path, like the M4 adapters, so a
   third module that wants to talk HTTP is still a conscious decision.
10. **Not built here:** the orchestrator, tool registry, tool-call validator, context assembly,
   retrieval, citations, the AI panel and the `/ai/turn` endpoint (later M10 packets);
   `/meta/capabilities` keeps reporting the assistant as "Not connected yet" until one of them
   can truthfully say otherwise.

## Alternatives considered

* Calling the NVIDIA API with a vendor SDK. Rejected: it adds a dependency and a second wire format
  to audit, and the OpenAI-compatible shape is what M10.4 standardizes on.
* Naming the model in code with a config override. Rejected (M10.1): "do not bake the model name
  into domain code"; the default lives in settings and `.env.example` only.
* Inferring capabilities from the model family. Rejected (M10.56).
* A built-in fallback provider for resilience. Rejected (M10.58): an unapproved model answering
  questions about money, silently, is worse than saying the assistant is unavailable.
* Putting the key on the shared HTTP client's default headers. Rejected: other callers of that
  client would send it too.

## Consequences

The assistant can be developed and tested end to end with no key and no network. Nothing proves the
real endpoint behaves as documented: the first live use will run `probe_capabilities` and may find
that tool calling or streaming is not supported by the chosen model, in which case the assistant must
say so rather than degrade quietly. The model's hidden reasoning is unavailable by design.

## Security/risk impact

The provider layer can only send text and declared tool schemas and receive text and tool-call
requests; it has no access to a broker, a database, a file or an arbitrary URL, and a credential
that is rejected or missing stops every call before any request is made. Redirects are refused so
the key cannot be sent to a host the owner did not configure. The key's absence from logs, errors,
reprs, settings dumps, API responses and the browser bundle is held by tests.

## Migration/rollback

No schema change. New settings fields (all optional, with safe defaults) and `.env.example` entries.

## Revisit trigger

A key becomes available (run the probe and record what the model really supports, then update
REV-NVIDIA); M9 closes (change this ADR's status from prototype); a second provider or a local NIM
is wanted (add a provider class, never a silent fallback); a model change (M10.57 regression
evaluation before the default moves).

## Verification sources

`spec/milestones/M10.md` M10.1-M10.5; `tests/unit/assistant/` (the contract's validation, the wire
format in both directions including every malformed shape, the provider against a mocked transport:
exact URL, header and body, every status, retries and `Retry-After`, redirects, streaming and early
close, health, and the credential's absence from every printed form; the probe; redaction; the
settings; the factory; the key's absence from `/meta/capabilities` and from the frontend source).
