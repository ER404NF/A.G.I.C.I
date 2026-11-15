# Runbook: recovering from failed polls (the dead-letter trail)

There is no queue of messages to replay. A poll either stores everything it read or nothing, and every
poll, failed ones included, leaves one row in `news_ingestion_runs`. That table is the dead-letter
trail: what failed, when, with which status, and for a parse failure the SHA-256 of the bytes that
could not be read. "Recovery" is fixing the cause and polling again.

## 1. List what failed

```sql
SELECT started_at, source_id, feed_url, outcome, http_status, error, payload_sha256
FROM news_ingestion_runs
WHERE outcome IN ('FETCH_FAILED', 'PARSE_FAILED')
  AND started_at > now() - interval '7 days'
ORDER BY started_at DESC;
```

Group them by cause before touching anything:

| Outcome and status | Meaning | Go to |
| --- | --- | --- |
| `FETCH_FAILED`, no status | network failure | `news-source-outage.md` |
| `FETCH_FAILED`, 429 | rate limited | `news-rate-limit.md` |
| `FETCH_FAILED`, 401/403 | refused | `news-rate-limit.md` |
| `FETCH_FAILED`, 5xx | the publisher is down | `news-source-outage.md` |
| `PARSE_FAILED` | an answer we could not read | `news-parser-breakage.md` |
| `CIRCUIT_OPEN` | no request was made | wait for `circuit_open_until` |

## 2. Fix the cause, then poll once

```text
trading-platform news poll --source <source id>
trading-platform news sources list
```

A feed that reads again shows `HEALTHY`. Items that were in the feed's window during the failure are
read now; each is stored once, with the time it was first read.

## 3. What can and cannot be recovered

* **Recoverable:** anything still in the feed's window. The next successful poll reads it.
* **Not recoverable:** items that rolled off the window while we could not read it. There is no
  backfill adapter. The gap is visible in the trail, so say so rather than back-date anything.
* **Not recoverable from the trail:** the bytes of a failed parse. Only their hash is kept (the
  payload of a poll that produced items is kept only where the source's copyright policy allows).
  To see what a feed is sending, request it once by hand.

## 4. Check nothing was half-written

```text
trading-platform news doctor
```

`revision chains`, `first-observed semantics` and `immutable observations` must read `PASS`. A poll
that failed part-way stores nothing, so they should; if one does not, stop and follow
`news-point-in-time-audit.md`.

## 5. Do not

* Do not delete `news_ingestion_runs` rows to tidy the health display: health is derived from them.
* Do not reset `source_cursors` to force a full re-read: it discards the validators and the failure
  count that keep the polling polite.
