# ADR-0059 --- M10 `POST /api/v1/ai/turn`: the assistant over server-sent events (M10.51, M10.60)

Status: Accepted (prototype; see ADR-0051)

Date: 2026-10-20

## Context

M10.51 asks for streaming over SSE with the events `run.started`, `message.delta`, `tool.requested`,
`tool.completed`, `citation.added`, `warning`, `message.completed` and `run.failed`, and says never to
expose hidden reasoning. M10.52 asks that the client can stop a run and that the server cancels the
provider stream, stops future tool calls and records the run as CANCELLED. M10.60 asks for per-user
limits (concurrent runs, requests per minute, tool calls per turn). M10.14-M10.15 say the chart
context is a server- or client-approved snapshot, never pixels. Until now the assistant was reachable
only from code.

## Source requirements

`spec/milestones/M10.md` M10.14-M10.15, M10.26, M10.51-M10.54, M10.60, M10.68.

## Decision

1. **One route.** `POST /api/v1/ai/turn` is owner-only and CSRF-protected like every mutation. It
   returns `text/event-stream` (`Cache-Control: no-store`), one frame per event
   (`event: <type>` / `data: <one line of ASCII JSON>`), so nothing in an answer, a title or a URL can
   end a frame early or start another (`assistant/sse.py`). The events are exactly M10.51's; the
   `citation.added` event is announced once per citation of a verified answer, in order of first use,
   before `message.completed`.
2. **The browser supplies a question, an optional replay time and an optional chart claim, and nothing
   else.** Unknown fields are refused (`extra=forbid`): no tools, no permissions, no model, no
   history, no user id. A time without a zone is refused, never read as local time; a question must
   have text and at most 8000 characters. The chart claim is an instrument, a timeframe (1 s to
   7 days), a visible range and the session and scale modes; the server checks it and builds the
   workspace itself (`build_chart_context`: the instrument must exist, the range is clamped to the
   decision time, symbol/market/source/quality/newest bar come from the master and the store).
3. **The server decides the rest.** The registry is `build_registry` (eleven read-only tools); the
   permissions are the signed-in owner's; the model is the configured fast model
   (`AI_MODEL_FAST`); the market data service is the one the chart routes use
   (`build_market_data_service`, shared); the provider is opened for the turn and closed with it
   (`open_provider`, inside the provider factory, which is where an HTTP client may live under the
   M1.32 boundary).
4. **Problems with the request are HTTP errors BEFORE the stream** (404 unknown instrument, 422 an
   impossible chart or question, 429 too many runs with `retry_after_seconds`); a request that is
   refused never reaches the model or takes a run slot. **Once the stream has started, everything that can
   go wrong is a `run.failed` event with a named code** (not configured, degraded, timeout, tool loop,
   internal), with HTTP 200 and an orderly end of stream, never a broken connection.
5. **Per-user limits** (`assistant/limits.py`): at most 2 runs in flight and 20 started per minute, in this
   process. A place is released when the stream ends however it ends; one that was never released (a
   client that vanished before the first byte) expires on its own 150 s after it was taken, a little
   past the 120 s turn bound. Tool calls per turn and the turn's duration are bounded by `LoopGuard`
   and the turn timeout; tokens per turn wait for the context-budget packet.
6. **A run is logged, not stored.** `LogRecorder` writes one line (run, user, status, error code, rounds,
   tool names, evidence and citation counts, regenerations, whether evidence was insufficient, tokens,
   replay time) and never the question, the answer or any tool result. Persisting runs, tool calls and
   evidence bundles (M10.64-M10.66) and conversations (M10.43-M10.47) is a later packet with a
   migration.
7. **Stopping.** *Superseded by ADR-0063:* a run now belongs to the server and goes on if the
   connection closes; it is stopped with `POST /ai/runs/{id}/cancel`, after which the orchestrator closes
   the provider stream, runs no further tool and records the run as CANCELLED (ADR-0053).
8. **The committed API contract was regenerated** (`packages/contracts/openapi.json`,
   `apps/web/src/api/schema.d.ts`); the drift check and the web typecheck pass.
9. **Not built:** the AI panel, conversations and history in the request, persisted runs, a separate
   cancel endpoint (closing the connection is the cancel), caching, token budgets and context
   assembly.

## Alternatives considered

* WebSocket multiplexing. Rejected for now (M10.51: SSE initially).
* Letting the browser name the model or the tools. Rejected (M10.68: authorization, allow-list and
  result size are code, not request fields).
* Taking the run slot before validating the question. Rejected after a test showed a question of only
  spaces would have leaked a slot and returned a 500: the request is validated, then the slot is taken.
* Storing the question and answer in the log. Rejected: private text does not belong in logs.

## Consequences

The assistant is reachable by the web app through one authenticated, rate-limited, cancellable stream,
and everything it can see is chosen by the server. Without a model key the stream is a single named
failure (`AI_NOT_CONFIGURED`), which is the honest state today.

## Security/risk impact

Owner and CSRF checks as for other mutations; request bodies cannot widen the tools, permissions or
model; limits bound a user's concurrent and recent runs; frames cannot be forged from outside text; the
log carries no private text.

## Migration/rollback

No schema change. A new router (`/api/v1/ai`) and a regenerated OpenAPI contract; removing the router
include restores the previous surface.

## Revisit trigger

Persisted conversations and runs exist (then history joins the request and the log recorder is
replaced); a second process or machine serves the API (then the in-process limiter needs shared
state); the AI panel needs a resumable stream.

## Verification sources

`spec/milestones/M10.md` M10.51-M10.52, M10.60;
`tests/integration/test_ai_turn_postgres.py` (auth and CSRF, the stream and its events, the question
and chart rules, the server-built chart, a replay, a tool turn with its citation, the fixed statement,
failures inside the stream, limits, the log, and the dependencies that connect the route),
`tests/unit/assistant/test_limits_and_sse.py` (limits, expiry, framing).
