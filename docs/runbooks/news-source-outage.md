# Runbook: a news source or feed is down or has gone quiet

A feed that cannot be read must not stop the others, must not be hammered, and must never be shown
as healthy. The collector enforces the first two; this is how to see what it recorded and what to do.

## 1. See where each feed stands

```text
trading-platform news sources list
trading-platform news doctor
```

`sources list` prints every configured feed with its health, the last successful read, the last new
item, and failures and new items in the last 24 hours. The states, in the order they are judged:
`DISABLED`, `AUTH_ERROR` (the last answer was 401/403), `RATE_LIMITED` (429), `PARSER_BROKEN` (an
answer that could not be read), `DEGRADED` (some other failure), `STALE` (no successful poll for three
intervals, at least an hour), `HEALTHY`.

A quiet feed is not a sick one. `HEALTHY` includes a poll that came back "not modified" or with no new
items; `STALE` means this app has not managed to **poll** the feed, not that the publisher published
nothing. A weekend with no items is `HEALTHY`.

## 2. Read the trail

Every poll, failures included, is one row:

```sql
SELECT started_at, outcome, http_status, items_seen, items_new, error, latency_ms
FROM news_ingestion_runs
WHERE source_id = 'fed_press' AND feed_url = 'https://www.federalreserve.gov/feeds/press_all.xml'
ORDER BY started_at DESC LIMIT 20;

SELECT consecutive_failures, last_http_status, last_error, last_success_at, circuit_open_until
FROM source_cursors WHERE source_id = 'fed_press';
```

Outcomes: `OK`, `NOT_MODIFIED`, `FETCH_FAILED`, `PARSE_FAILED`, `CIRCUIT_OPEN` (no request was made).

## 3. What the collector already did for you

* Only a network failure, a 429 and a 500/502/503/504 are retried (at most three attempts per poll,
  with backoff and jitter, and the server's `Retry-After` honoured up to an hour). A 401/403 is never
  retried.
* After five failed polls in a row the feed's circuit opens: no request is made until the cooldown
  ends (five minutes, growing, never more than six hours). A refusal opens it for six hours at once.
  The state is in the database, so a restart does not forget it.
* One feed failing does not stop another; a cycle polls them one at a time with a gap between two
  requests to one host.

## 4. What to do

1. **Look at the status code before anything else.** 5xx or network: the publisher or the path is
   down; wait. 429: see `news-rate-limit.md`. 401/403: see `news-rate-limit.md` (a refusal). A 200 that
   fails to parse: see `news-parser-breakage.md`.
2. **Do not retry by hand in a loop.** `news poll --source <id>` polls the feeds that are due;
   `--force` makes every feed due but **never** overrides an open circuit, on purpose.
3. **Do not disable the source to make the warning go away.** `enabled: false` in the file shows as
   `DISABLED`, which is honest, but then nothing watches it.
4. After the cooldown, `news poll --source <id>` once. A `HEALTHY` feed with `items_new > 0` or
   `NOT_MODIFIED` is recovered.

## 5. What an outage costs, stated plainly

A feed is a window of recent items. Items published while the collector could not read it and that
rolled off the window before it could are **not collected**, and there is no backfill adapter. The gap
is knowable from the trail (the poll times, and `last_success_at`), not recoverable from the feed. The
point-in-time guarantee still holds: nothing is back-dated, an item is first observed when it was
first read.

## 6. If a source stays down

Say so where you use its news (the Sources tab shows the state and the reason), and decide whether to
look for another official feed for the same publisher. Add it to `config/news_sources.yaml` only after
fetching and parsing it for real, then `news sources sync`.
