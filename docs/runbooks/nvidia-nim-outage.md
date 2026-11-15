# Runbook: the model service is unavailable

**What the user sees:** a turn ends with `AI_ASSISTANT_DEGRADED` ("The assistant's model is unavailable
right now. Nothing was changed; try again later."). Nothing else in the product is affected: the
assistant only reads, and no other feature calls the model.

## 1. Confirm it is the provider, not us

* The log line `assistant run <id> failed: <CODE>` (logger `trading_platform.assistant`) names the
  provider error: `PROVIDER_UNAVAILABLE`, `PROVIDER_TIMEOUT`, `PROVIDER_RATE_LIMITED` or
  `PROVIDER_STREAM_INTERRUPTED` are the ones reported as degraded. A bad key is `PROVIDER_UNCONFIGURED`
  / `PROVIDER_AUTH` and is *not* an outage (see the rate-limit runbook and `.env.example`).
* `ai_runs` has the failure as `status = 'FAILED'`, `error_code = 'AI_ASSISTANT_DEGRADED'` and a
  `started_at`; a burst of those is an outage, a single one is noise.
* `GET /api/v1/ai/status` only says whether a key exists; it does not call the provider. Do not read a
  "configured: true" there as "up".

## 2. Do not work around it

The provider layer retries only transient failures (three attempts, backoff, a `Retry-After` honoured up
to a ceiling) and never retries mid-stream. There is no fallback provider, by design (M10.58): a second
model would change what answers mean. Do not add one in a hurry.

## 3. While it lasts

Tell the user the assistant is paused; everything else works. Chart, filings and news are unchanged.

## 4. Afterwards

Run the capability probe once (`probe_capabilities` in `assistant/capabilities.py`) before trusting the
model again if the provider announced a change, and note the outage in the evidence file.
