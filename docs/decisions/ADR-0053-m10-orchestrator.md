# ADR-0053 --- M10 assistant orchestrator: the turn, its events, its bounds and its record

Status: Accepted (prototype; see ADR-0051)

Date: 2026-10-20

## Context

M10.6 draws the assistant as an orchestrator around the model ("the LLM is one component, not the
application controller"); M10.8 gives the loop; M10.51 names the events the user sees; M10.52 says
what stopping means; M10.54 what is kept and what never is; M10.57 what to record about which
assistant ran; M10.58 how a failing provider is reported; M10.59 and M10.61 the time and loop
bounds; M10.26-M10.27 that point-in-time limits are enforced by the tool layer and not by prompt
wording; M10.29 that external text is untrusted data. The provider layer (ADR-0051) and the tool
framework (ADR-0052) exist; nothing yet ties them into a turn.

## Source requirements

`spec/milestones/M10.md` M10.6-M10.8, M10.11, M10.26-M10.29, M10.51-M10.54, M10.57-M10.59, M10.61;
`spec/SECURITY.md`.

## Decision

1. **One controller, `Orchestrator.run(TurnRequest)`**, an async generator of exactly the M10.51
   events (`run.started`, `message.delta`, `tool.requested`, `tool.completed`, `warning`,
   `message.completed`, `run.failed`; `citation.added` arrives with citations). Each has a JSON
   form for the browser stream. The model's reasoning has no event and no field.
2. **The turn.** The system policy (versioned; `PROMPT_VERSION`) comes first, then earlier user and
   assistant text (a `TurnRequest` refuses any other role in the history, so a stored message cannot
   smuggle in a system or tool instruction), then the question. The model is offered only the tools
   the turn may use. Tool calls are run by `run_tool_call` (ADR-0052), sequentially and in order,
   and each result goes back as a tool message. Text the model writes before a tool call is streamed
   but is not the answer: `message.completed` carries the last round's text and is authoritative.
3. **Tool results are data.** A successful result is wrapped in `<external_evidence tool="...">` and
   `</` inside it is escaped as `<\/` (the same JSON string), so source text cannot close the fence;
   the policy tells the model to treat anything inside as quoted text. A rejected call's message is
   the application's own rejection JSON, never wrapped, and carries only validator paths and rules.
   Prompt wording is not the defence: the tools stay allowlisted and independently authorized.
4. **Point in time is enforced by the tool layer.** `ToolSpec.honors_as_of` defaults to **False**:
   in point-in-time mode only tools that declare they honour `as_of` are offered, a tool the model
   names anyway is `POLICY_VIOLATION`, and a tool that runs receives `as_of` from the server
   (`ToolContext`), never from the model. If no tool qualifies the user gets an `AI_NO_TOOLS`
   warning rather than an ungrounded answer that looks grounded.
5. **Bounds.** The whole turn has a hard bound (120 s, M10.59): provider reads and tool runs are
   limited to what is left, and over it the run fails with `AI_TURN_TIMEOUT`; a slow first token
   draws one `AI_SLOW_FIRST_TOKEN` warning at 10 s. The tool loop is bounded by `LoopGuard`
   (ADR-0052): over a bound the round is refused, every call in it gets a tool message (the
   protocol needs one), a warning is raised, the model is told in an application notice that no
   tools remain and is offered none, and it must answer from what it has; if it still asks for tools
   with no text the run fails `AI_TOOL_LOOP`, and tool requests that come with a text answer are
   ignored in favour of the answer. (The notice is a `user`-role message because chat templates
   commonly accept a system message only first; it is application text, marked as such.)
6. **Failures are named, never quoted.** A provider that is unavailable, slow, rate limited or cut off
   is `AI_ASSISTANT_DEGRADED`; an unconfigured one `AI_NOT_CONFIGURED`; a refusal or malformed
   response `AI_PROVIDER_ERROR` with the provider code only; anything unexpected `AI_INTERNAL_ERROR`
   with nothing of the exception in the message. There is no fallback to another provider (M10.58).
7. **Stopping.** Closing the event stream or cancelling the task closes the provider stream (a read
   that is still pending is cancelled and awaited first, because a generator cannot be closed while
   a read is inside it), runs no further tool and records the run as `CANCELLED`. The status is set
   before the final event is yielded, so a consumer that leaves at `message.completed` or `run.failed`
   does not turn a finished run into a cancelled one.
8. **The record** (`RunRecord`, saved exactly once by a `RunRecorder` on every exit, shielded from
   cancellation, and a recorder that fails does not fail the run): run, user, provider, model,
   prompt version, tool registry version and fingerprint, `as_of`, the tools offered, a trace entry
   per tool call (arguments up to 4000 characters, outcome, reason, duration, size, and a hash of
   the result), rounds, usage summed over rounds, the final answer, status and failure code. This is
   the audit trail M10.54 says is sufficient; hidden reasoning is never kept. Persisting records in
   the database comes with the conversation model.
9. **Not built here:** conversation storage, token budgets and context assembly (M10.28-M10.32),
   rate limits (M10.60), structured answers, citations and their verifier (M10.33-M10.41), the
   `/ai/turn` endpoint and its SSE, the AI panel, any real tool, and the audit event names for
   rejected tool calls and failed runs (added with persistence).

## Alternatives considered

* `asyncio.timeout` around the whole body. Rejected: in an async generator the timeout's
  cancellation lands in whatever task is iterating it, which may be the consumer's own code.
* Buffering each round's text to know whether it is the answer. Rejected: it removes streaming for
  every answer; the final event is authoritative instead.
* Executing a round's tool calls concurrently. Rejected for now: order and trace determinism matter
  more than latency at this size, and each call is already bounded.
* A `system` message for the no-more-tools notice. Rejected: not accepted mid-conversation by every
  chat template.

## Consequences

A turn can be run and tested end to end with the scripted provider, with every bound, failure and
stop path pinned. Some behaviour (that pre-tool text streams and is later superseded, that a refused
round is answered with a `user`-role notice) is a judgement about how real chat servers behave and
should be rechecked on the first live run.

## Security/risk impact

Nothing in a turn can place an order, read a secret or reach a URL: the model can only name tools in
the registry, every call passes ADR-0052's checks, results are bounded and fenced, a hostile result
cannot end its fence, an exception message cannot reach the model, point-in-time limits do not depend
on the model's cooperation, and a failing provider ends the run rather than substituting another.

## Migration/rollback

No schema change. `ToolSpec` gained `honors_as_of` (default False, part of the registry fingerprint).

## Revisit trigger

The first live run (chat-template behaviour of the notice and of tool-call text); persistence of
runs; a tool that must run concurrently; token budgets (M10.31-M10.32).

## Verification sources

`spec/milestones/M10.md` M10.6-M10.8, M10.26-M10.29, M10.51-M10.61;
`tests/unit/assistant/test_orchestrator.py` (the events, what the provider is sent, tool rounds and
fencing, rejection and unknown tools, point-in-time, the loop and round and call bounds, every
failure class, the turn bound, stopping and the recorded status, the record),
`test_prompts_and_runs.py` (the policy, the fence, the request, the events' JSON).
