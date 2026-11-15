# Runbook: the model service says "too many requests"

Two different limits meet here; find out which one first.

## Ours (per user): `RATE_LIMITED` as an HTTP 429 before any stream

At most 2 turns in flight and 20 started per minute per user, in this process (`assistant/limits.py`). The
answer carries `retry_after_seconds` and the panel shows "Try again in N seconds". Nothing reached the
model. A place is released when a stream ends however it ends, and expires by itself after 150 s if a
client vanished. If a user is stuck at 2 in flight with nothing running, restart the API process (the
limiter is in memory) and report it: it means a stream was not released.

## Theirs: `PROVIDER_RATE_LIMITED` inside the stream

The provider answered 429. The turn ends `AI_ASSISTANT_DEGRADED`. The provider layer already waited for
`Retry-After` (up to a ceiling) and retried before giving up, so retrying at once only makes it worse.

* Slow down: one turn at a time per user is the default shape of use.
* Check whether the key shares a quota with something else.
* The hosted free endpoint's quotas and terms are *unverified* (ADR-0051). If this recurs, the answer is a
  plan or key with known limits, not a larger retry count.
