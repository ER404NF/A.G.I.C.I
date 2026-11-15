# ADR-0062 --- M10 stored conversations and the run audit (M10.43-M10.47, M10.64-M10.66)

Status: Accepted (prototype; see ADR-0051)

Date: 2026-10-31

## Context

Until now a conversation with the assistant lived in the page: close the panel and it was gone, and
the only record of a run was one log line (ADR-0059). M10.43-M10.47 ask for private, stored
conversations (global, instrument-bound or replay-bound, with a durable history strategy that does not
resend everything) and M10.64-M10.66 ask for an audit of every run: which assistant ran, what it was
given, which tools it called with what result, and what evidence it was shown, so that an answer can
be traced later.

## Source requirements

`spec/milestones/M10.md` M10.43-M10.47, M10.54 (no hidden reasoning stored), M10.64-M10.66,
M10.125 (sign-out clears the private AI cache).

## Decision

1. **Five tables** (`ai_conversations`, `ai_messages`, `ai_runs`, `ai_tool_calls`, `ai_evidence`;
   migration `a1c3e5f70023`, generated against the real database, reviewed, round-tripped through
   downgrade and upgrade). Hidden reasoning has no column. Raw tool arguments are not stored, only their
   SHA-256; the question, the answer and the citations are in `ai_messages` and nowhere else.
2. **Privacy is enforced twice.** Every store method takes the user id and filters by it, so another
   user's conversation, or an archived one, is "not found" (404, the same envelope as a missing one).
   And the database refuses the crossing: a message or a run points at its conversation through a
   composite foreign key `(conversation_id, user_id)`, and a message at its run through
   `(run_id, user_id)`, so no application bug can attach one user's row to another's.
3. **Only a delivered answer joins a conversation.** A COMPLETED turn adds its question and the verified
   answer (with the citations the user was shown, as the server built them) as the next two messages
   in a transaction of its own; a turn that fails or is stopped leaves its audit and no messages. The
   audit is saved first, so a conversation archived while the turn ran cannot lose it. The conversation
   row is locked with `FOR NO KEY UPDATE` while messages are appended: `FOR UPDATE` deadlocked against
   the key-share lock that a run insert takes through the foreign key (found by a concurrency test).
4. **History is server-side and is context, not evidence (M10.45, M10.46).** `POST /ai/turn` takes an
   optional `conversation_id`; the server loads the last 12 messages and sends them to the model
   (never from the browser, which still cannot send history). Source markers (`[E3]`) are stripped
   from earlier answers because their ids belong to the run that issued them, and the system prompt
   (version 4) says an earlier answer is not a source: look it up again with a tool. The context budget
   (ADR-0061) still applies, dropping the oldest history first. Summarising old turns is not built.
5. **Bindings (M10.47).** A conversation is `GLOBAL`, `INSTRUMENT_BOUND` (stores the instrument, never a
   price) or `REPLAY_BOUND` (stores the replay time). A replay conversation never silently goes live
   (its turns use its time; a different time in the question is a 422); an instrument conversation
   refuses a chart of another instrument. The database checks that the scope matches its binding.
   Each turn stores its own context snapshot (the chart the server built) with the run.
6. **REST** (`/api/v1/ai/conversations`, owner-only, CSRF on mutations): create, list (newest first),
   read with messages, rename, and delete, which **archives** (`archived_at`; nothing is destroyed,
   as with watchlists). Titles are the user's words, trimmed to one line and at most 120 characters;
   an untitled conversation is named once from its first question.
7. **Times leave the store in UTC.** The database session reports `timestamptz` in its own zone
   (`+07:00` on this machine); the first replay test showed the zone leaking into the prompt, so every
   time read from these tables is converted to UTC, as the calendar tool's times are.
8. **The audit never breaks an answer.** The run is logged (as before, no private text) and stored; if
   storing fails the failure is logged and the answer, already streamed, stands.
9. **The web panel** has a conversation selector (new, stored ones, rename, delete with a confirm).
   The first question of a new conversation creates it (a failure to create fails that turn, with the
   server's reason); the panel returns to the last open conversation when reopened; signing out clears
   the cached list and the remembered choice (`'ai'` is now a private query root). A stored exchange is
   shown with its answer and sources; an empty conversation is hidden from the list unless it is open.

## Alternatives considered

* Persisting the user message when the turn starts. Rejected: a failed or stopped turn would leave
  questions with no answer in the history the model is sent.
* Adding `conversation_id` to the `run.started` event. Rejected: M10.51 names its events and fields;
  an explicit create call gives the page the id without changing the stream.
* Hard-deleting a conversation. Rejected for now: archive matches the product's other lists and keeps
  the audit's `conversation_id` valid.
* Storing raw tool arguments. Rejected (M10.65: sensitive arguments may need redaction); the hash
  proves what was asked without keeping it.

## Consequences

Conversations survive the panel and the page; every run, including failures and stops, is auditable
down to the hashes of what the model saw. Retention and export of the audit are not decided. The
`retrieval_version` column exists but is unused until retrieval does (M10.27-M10.31).

## Security/risk impact

User-private by query and by constraint; no credentials, hidden reasoning or raw tool arguments are
stored; the browser still supplies no history, tools or model.

## Migration/rollback

One migration (five new tables, no change to existing ones); downgrade drops them. Removing the
`conversation_id` handling restores stateless turns.

## Revisit trigger

A retention policy or export is needed; summarising old turns (M10.45) is built; runs need to be listed
in the UI; a second process needs the lock to be cross-process (it already is: it is a row lock).

## Verification sources

`spec/milestones/M10.md` M10.43-M10.47, M10.64-M10.66, M10.125.
