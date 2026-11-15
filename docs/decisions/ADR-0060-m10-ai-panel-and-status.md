# ADR-0060 --- M10 the AI panel in the web app and `GET /api/v1/ai/status` (M10.48, M10.51, M10.99-M10.104)

Status: Accepted (prototype; see ADR-0051)

Date: 2026-10-20

## Context

ADR-0059 made the assistant reachable over `POST /api/v1/ai/turn`, but the web app still showed a
placeholder dialog ("AI research is not connected yet."). The panel has to be honest in the state the
product is in today (no model key exists, no live model call has ever been made) and correct in the
state it is built for (a configured model, a streamed and cited answer). Four things had to be decided:
how the page learns whether the assistant is connected, how a stream is read in the browser, how an
answer and its citations are drawn, and how the chart the user is looking at reaches the question.

## Source requirements

`spec/milestones/M10.md` M10.14-M10.15 (chart context is a snapshot, never pixels), M10.36-M10.40
(citations from the ledger), M10.48 (the panel), M10.51-M10.52 (events, stop), M10.99-M10.104 (what is
shown, Markdown as untrusted, links only from `Citation.source_url`).

## Decision

1. **The page asks the server whether the assistant is connected.** `GET /api/v1/ai/status` (owner
   only, read only) returns `{configured, model}`: configured means the chosen provider is a real one and
   its key exists. It does not call the provider and never returns the key or a part of it. With no key
   the panel says "AI research is not connected yet." and offers nothing to type into, exactly as the
   placeholder did; only a configured model gets the conversation. While the answer is pending the panel
   says it is checking. It never claims a connection it has not seen.
2. **One HTTP client.** The stream is read through the same `openapi-fetch` client as every other call
   (`parseAs: 'stream'`), so base URL, credentials, the CSRF header and error mapping are unchanged; the
   test that forbids `fetch(` outside `src/api/` still passes. A refusal before the stream (404, 422,
   429) arrives as the usual error and is turned into a sentence (`describeFailure`: a rate limit says how
   long to wait); a failure inside the stream is the named `run.failed` event.
3. **A strict reader.** `parseAiEvents` accepts only the events of M10.51 with the fields they are
   specified to have; anything else (a frame that is not JSON, an unknown type, a missing field) ends the
   turn as "the reply could not be read. Nothing was changed.". A stream that ends without
   `message.completed` or `run.failed` is a failure too; nothing is guessed.
4. **A turn is a reducer.** `turn-state.ts` folds events into a turn (steps, warnings, answer,
   citations, failure) so every way a turn can end (completed, failed, stopped) is one state, and the
   view is a pure function of it. Stop aborts the request (the server closes the provider stream and
   records CANCELLED, ADR-0059); leaving the page and clearing the conversation abort too. A conversation
   lives in page memory only; stored conversations are a later packet.
5. **Text is text.** The question and the answer are rendered as text nodes, never as HTML or Markdown
   (a hostile answer cannot create an element). A source marker `[E#]` in the answer becomes a numbered link
   to its source card only if the server sent that citation; one it cannot match stays as written;
   `[general]` is shown as "(general knowledge)". A source card shows what the server said (title,
   publisher, locator, times in UTC) and links to the source only when the address is `https:`
   (`target=_blank`, `rel="noopener noreferrer"`); a script, data, relative or plain-http address gets no
   link. An answer that is the fixed insufficient-evidence statement says it is not a finding. Tool names
   never reach the user: each is mapped to a plain phrase ("Read price bars").
6. **The chart reaches the question as a claim the server checks.** The price chart publishes a small
   snapshot (instrument, symbol, timeframe, visible range, session and scale modes) to a module-level
   store (`features/ai/chart-context.ts`) when its viewport is known, and withdraws it when the
   instrument or timeframe changes or the chart unmounts, so the panel never offers a chart that is not
   open. The user sees the chart chips and can remove the chart context for a question. The server
   treats it as a claim (ADR-0059): it checks the instrument, clamps the range and fills in everything
   else.
7. **Docked on desktop, a modal sheet on compact screens (M10.48).** On desktop the panel is an
   `<aside aria-label="AI Research">` at the right of the page, beside the chart and not over it: no focus
   trap, the page stays usable, Escape (from inside it) or Close puts focus back on the launcher. It is
   resizable (a vertical separator: drag, Left/Right, Shift for bigger steps, Home/End; 320-640 px; at most
   half the window) and remembers its width in the audited UI-preferences module. On compact screens the
   same body is the full-height modal dialog it began as. The launcher says what it controls
   (`aria-controls`, `aria-expanded`) on desktop and `aria-haspopup="dialog"` on compact screens. This
   replaces the M2 "AI dialog" on desktop (M10 is the later spec); the M2 tests, the accessibility scan and
   the desktop visual baseline were updated to match, and the visual spec now mocks `GET /ai/status` (an
   unmocked call reached the dev server, got a 401 and signed the page out).

## Alternatives considered

* Letting the panel try a turn and show the failure. Rejected: a question typed into a panel that cannot
  answer is a worse experience than saying so first, and it would send the question to the server for
  nothing.
* `EventSource`. Rejected: it cannot send a POST body or the CSRF header.
* Rendering Markdown. Rejected for now (M10.103 asks for a safe subset; text is the safe subset until a
  sanitizing renderer is chosen).
* Reading the chart from the DOM or a screenshot. Rejected (M10.14: never pixels).

## Consequences

With no key the product behaves as before and says so; with a key it has a working, cancellable,
cited conversation. The panel cannot show a claim the server did not verify, and cannot be made to show
markup by a model's output.

## Security/risk impact

No credential reaches the browser; the status route returns a boolean and a model name. Outside text is
fenced on the server and rendered as text in the browser. Links come only from server-built citations
and only over `https:`.

## Migration/rollback

No schema change. One new read route (and a regenerated OpenAPI contract and types); the panel replaces
the placeholder dialog and can be reverted without touching data.

## Revisit trigger

A sanitizing Markdown renderer is chosen (M10.103); conversations are stored (then the in-memory
conversation is replaced); the panel is docked (a layout change); a streaming protocol other than
`fetch` is needed.

## Verification sources

`spec/milestones/M10.md` M10.14-M10.15, M10.36-M10.40, M10.48, M10.51-M10.52, M10.99-M10.104.
