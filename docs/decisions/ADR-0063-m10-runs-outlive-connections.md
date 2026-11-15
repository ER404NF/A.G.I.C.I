# ADR-0063 --- M10 a run belongs to the server: numbered events, reconnect and an explicit stop (M10.52, M10.100, M10.101)

Status: Accepted (prototype; see ADR-0051)

Date: 2026-10-31

## Context

ADR-0059 tied a turn to its HTTP stream: closing the connection cancelled the model run. That is
fragile on a real network and a poor use of a model call that has already been paid for in time. The
spec asks for the opposite: events carry `run_id` and `sequence` (M10.100); a client that loses the
stream can reconnect with the run id and the last sequence, duplicate deltas are ignored, and a second
model run is never started automatically (M10.101); and stopping is something the client asks for
explicitly, after which the server cancels the provider stream, runs no more tools and records
`CANCELLED` (M10.52).

## Source requirements

`spec/milestones/M10.md` M10.52, M10.100, M10.101, M10.102 (completion announced once).

## Decision

1. **A run runs in a task of its own** (`assistant/run_manager.py`, `RunManager.start`), not inside the
   request. The orchestrator is unchanged; the manager consumes its events into a list, numbering each
   (`sequence` 1, 2, 3 ...) and stamping the `run_id`. `POST /ai/turn` starts the run and streams that
   list from the start; if the connection drops the run goes on, up to its own bounds (the 120-second
   turn bound, the tool-loop bounds), and its place under the per-user limits is given back when the run
   ENDS, not when a reader leaves.
2. **Reading again never starts anything.** `GET /ai/runs/{run_id}/events?after=N` (or the browser's own
   `Last-Event-ID`; the further of the two wins) replays the events with a sequence above N and then
   follows the run to its end. Any number of readers may attach; each frame carries `id: <sequence>`.
3. **Stopping is explicit.** `POST /ai/runs/{run_id}/cancel` (CSRF-protected, 202) stops the task: the
   orchestrator closes the provider's stream, runs no more tools and records the run `CANCELLED` (as in
   ADR-0053); the event list then ends with `run.failed` carrying `AI_RUN_CANCELLED`, so every reader
   learns how it ended, and the page shows that as a stop, not a failure. Cancelling a run that has ended
   says `ALREADY_ENDED` and changes nothing.
4. **Privacy and retention.** A run is visible only to the user who started it; someone else's run, an
   unknown one and a forgotten one are the same 404. Finished runs are kept five minutes so a reader cut
   off just before the end can still read it, then dropped (the run's audit and, for a delivered answer,
   the conversation hold the lasting record, ADR-0062). Application shutdown cancels runs still going.
5. **A failure to open the model connection is an event.** Anything that raises inside a run ends it
   with `run.failed` (`AI_INTERNAL_ERROR`, no exception text) instead of a broken response.
6. **The page picks a run up again** (`use-conversation`): when a stream ends without an answer or a
   failure of its own, or the network drops after the run was announced, it reads the same run from the
   last sequence it saw, up to five tries in a row with a growing pause (progress resets the count), and
   ignores any event at or below the last sequence. Before the run is announced there is nothing to pick
   up, so that is an ordinary error; a run the server no longer has, or five failed tries, is "the
   connection was lost" and the answer may still appear in the conversation. Stop tells the server to
   stop and then stops reading; closing the panel only stops reading (the run goes on and its answer is
   kept in the conversation); clearing the conversation or opening another one stops the run.
   **Reopening the panel picks the run up again:** the page remembers, in memory only, the run it is
   waiting for (`features/ai/active-run.ts`: run id, question, conversation), set when the run is
   announced and dropped when it ends, fails or is stopped on purpose, and when the user signs out
   (`clearPrivateData`). A panel closed meanwhile does not drop it. When the panel opens on a
   conversation with a remembered run, it loads the stored exchanges and then, unless one of them
   already carries that run id (the run finished while the panel was closed), reads the run again from
   the start (`after=0`) as a turn of its own under them; a run the server has already forgotten, and
   of which nothing was seen, is dropped without a word because its answer is in the stored
   conversation. Reopening never starts a model run.
7. **In memory.** Like the limiter, the run list lives in this process; a second API process would need
   shared state. The events of one run are bounded by the loop guard (eight rounds, twenty calls), so the
   list is small.

## Alternatives considered

* Keeping "connection closed = cancelled". Rejected: it makes a network blip cost a model run and the
  user their answer, and contradicts M10.101.
* A durable queue and worker for runs. Rejected for now: a turn is two minutes at most and the audit
  already survives a restart; a restart ends the run (recorded as cancelled by shutdown).
* Resuming by re-asking the model with the partial answer. Rejected: never a second model run.

## Consequences

A dropped connection no longer loses an answer; Stop really stops the model; a user can close the panel
mid-run and, on reopening, watch it carry on (or find the finished answer in the conversation). An
unattended run costs a lease until it ends (two at a time per user, at most two minutes each). The
remembered run lives only in the page's memory: a reload forgets it and the exchange then appears in the
stored conversation once the run has completed. Only one run is remembered at a time, which matches the
one-turn-at-a-time panel.

## Security/risk impact

Run ids are unguessable UUIDs and are checked against the signed-in user on every read and stop; cancel
needs CSRF; the events carry nothing the original stream did not.

## Migration/rollback

No schema change. New routes and a regenerated contract. Returning to "closing cancels" means removing
the manager from the turn route.

## Revisit trigger

More than one API process; a run needs to outlive a restart; per-run event retention needs to be longer
than five minutes.

## Verification sources

`spec/milestones/M10.md` M10.52, M10.100, M10.101.
