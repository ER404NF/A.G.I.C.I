# Runbook: SEC rate limit or block (M8.100)

Applies to every request to `www.sec.gov` and `data.sec.gov` made through `providers/sec/`
(`fair_access.py`): submissions, company facts, the ticker file and the archive. SEC itself is parked until the
owner sets a contact address (OWNER-ACTIONS 1); nothing contacts it before that.

## What the code does

* Identifies itself: `User-Agent: <SEC_USER_AGENT_APP_NAME> <SEC_USER_AGENT_CONTACT_EMAIL>` (SEC's required
  format, M0.8.2). Without both variables no request is made.
* Stays below SEC's published maximum of 10 requests a second: a token bucket of 8 a second (burst 8),
  waited for before EVERY attempt, retries included (`SEC_SAFE_REQUESTS_PER_SECOND`).
* A 5xx is retried on the shared schedule (0, +1, +2, +4, +8 s with jitter); a **429 or 403 is never retried**
  and is returned at once (`SEC_RETRY_POLICY`), so the caller backs off instead of hammering.
* Responses are cached where SEC's rules allow (`FileResponseCache`, company facts have their own TTL), which is
  the cheapest way to stay under any limit.

## When SEC answers 429 or 403

1. Stop. Do not rerun the failing job in a loop and do not raise the rate.
2. Check the declared identity: the User-Agent must be a real contact address you control
   (`trading-platform data-source-check` shows whether it is declared; it never prints the address into logs).
3. Look at what ran: a bulk backfill through the per-company endpoints is the usual cause. Large backfills
   should use SEC's bulk files (`submissions.zip`, `companyfacts.zip`) imported offline
   (`fundamentals` commands, M8.11), which make no per-company requests.
4. Wait at least ten minutes before one polite request. A block that continues after that, with a correct
   identity and a low rate, is SEC's to lift: write to the contact address SEC published on its fair-access
   page; do not rotate addresses or hosts to get around it.
5. Record what happened in `docs/evidence/` with the time, the endpoint and the status.

## What not to do

No second User-Agent, no proxy, no retry loop, no parallel workers. The limiter is per process: two processes
each get their own bucket, so never run two SEC jobs at once.
