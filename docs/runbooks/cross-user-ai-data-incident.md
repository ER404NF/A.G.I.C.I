# Runbook: one user saw another user's AI data

This is a privacy incident. Treat it as one: stop, preserve, then investigate.

## Where the boundary is

Every conversation, message and run belongs to one user. All store methods filter by the user id; the
database additionally refuses a message or a run that points at another user's conversation through
composite foreign keys (`fk_ai_messages_conversation_user`, `fk_ai_runs_conversation_user`,
`fk_ai_messages_run_user`). A conversation that is someone else's behaves as missing (404). The browser
never sends history, tools or a model.

## Steps

1. Preserve: copy the log lines and the affected `ai_conversations` / `ai_messages` / `ai_runs` rows
   before changing anything.
2. Reproduce with `tests/integration/test_ai_conversations_routes_postgres.py` (the IDOR tests) and
   `test_assistant_conversations_postgres.py`; a leak that those tests do not catch is a missing test, so
   write it first.
3. Check the three places a leak could hide: a query without `user_id`, a cache key without the user
   (the web cache is dropped on sign-out; `'ai'` is a private query root), and the in-process run limiter
   (keyed by user).
4. The evidence a message cites is rebuilt from the run (`ai_evidence`), which is reachable only through
   the user's own run.
5. Tell the owner what was exposed and for how long. Fix, add the test, record it in the evidence file.
