# Runbook: a source rate-limits or refuses us (`RATE_LIMITED`, `AUTH_ERROR`)

Two different answers, handled differently, and neither is ever worked around.

## RATE_LIMITED: HTTP 429

The source said "too many requests". The collector honours `Retry-After` (up to an hour), opens the
feed's circuit for the time the server stated, and makes no request while it is open.

1. Check `circuit_open_until`:
   ```sql
   SELECT feed_url, last_http_status, last_error, circuit_open_until
   FROM source_cursors WHERE source_id = '<source id>';
   ```
2. Do nothing until it passes. `news poll --force` does not override an open circuit.
3. If it recurs, **raise `poll_interval_seconds`** for that feed in `config/news_sources.yaml` (the
   file refuses anything under 60 seconds) and run `news sources sync`. Polling less often is the fix;
   there is no setting that polls harder.

## AUTH_ERROR: HTTP 401 / 403

The source refused us. This is **never retried** and the circuit stays open for six hours.

* A 403 with an HTML body ("Access Denied") is a block by the publisher's edge, usually because of
  request volume or an identity it will not accept. Retrying makes it worse.
* Some publishers ask automated clients to put a contact address in the user agent (the SEC does; the
  Bureau of Labor Statistics refused the generic user agent on 2026-10-19). Whether to put an address
  in `config/news_sources.yaml` is the **owner's decision**: it is personal data sent to a third
  party. Do not add one on your own initiative.

### What to do on a refusal

1. Stop requesting that host. Not with `curl`, not in a test, not "just once more".
2. Read the trail for what led up to it:
   ```sql
   SELECT started_at, outcome, http_status FROM news_ingestion_runs
   WHERE source_id = '<source id>' ORDER BY started_at DESC LIMIT 30;
   ```
3. Tell the owner which source, which status, and since when. The decision is theirs: wait for it to
   clear, lengthen the interval, add a contact address to the user agent, or drop the feed.
4. After the circuit has closed, poll that source **once**: `news poll --source <id>`.

## Keeping out of trouble

* The scheduler polls one feed at a time and leaves at least two seconds between two requests to one
  host; do not add a second poller (a second `news watch`, a cron, a script) against the same host.
* Conditional requests (`ETag` / `Last-Modified`) make an unchanged feed cost a `304`; do not clear
  `source_cursors` to "reset" a feed, because that throws the validators away.
* Live checks of a source should use `news poll --source <id>` for one source at a time.
