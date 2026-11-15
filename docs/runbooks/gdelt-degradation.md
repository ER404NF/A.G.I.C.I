# Runbook: GDELT discovery is failing or misbehaving

GDELT is a lead source (ADR-0048). When it is down, slow, refusing or answering oddly, **the official
feeds are unaffected**: they are asked first in every poll cycle and discovery only gets what time is
left. Nothing that matters for a decision rests on a lead, so the response is to stop asking and tell
nobody to panic.

## 1. See what is happening

```
trading-platform news discovery list
trading-platform news doctor
```

and the trail per query:

```sql
SELECT started_at, outcome, http_status, items_seen, items_new, error
FROM news_ingestion_runs WHERE source_id = 'gdelt' ORDER BY started_at DESC LIMIT 30;

SELECT feed_url, last_http_status, last_error, consecutive_failures, circuit_open_until
FROM source_cursors WHERE source_id = 'gdelt' ORDER BY last_attempt_at DESC;
```

`feed_url` is the whole request, so it names the question.

## 2. What the symptoms mean

| You see | It means | Do |
| --- | --- | --- |
| `PARSE_FAILED` with a sentence in `error` ("GDELT did not answer with a list of articles: '...'") | GDELT refused or rejected the query in words, not JSON (a phrase too short, a rate message) | read the sentence; if it names the query, fix or switch off that query; if it is a rate message, see below |
| `FETCH_FAILED` 429 and a `circuit_open_until` | GDELT said slow down; that query's circuit is open for as long as it asked | nothing: it is tried again after that time. If it recurs, raise `--interval-minutes` for the class |
| `FETCH_FAILED` 5xx or network errors on every query | GDELT is down or unreachable | nothing: each query backs off on its own; the official feeds are not waiting for it |
| `OK` with `items_seen` 0 for a query that used to find things | the look-back is too short, the terms too narrow, or GDELT is behind | widen the look-back; compare with a browser search by hand; do not widen the terms to "news" (the code refuses) |
| `PARSE_FAILED`, error mentions a size limit | an answer larger than a feed may be | lower `--max-records` |
| a lead you do not believe | discovery finds links, not truth | nothing: leads are never events and are labelled; see below |

## 3. Stop asking

* One query: `news discovery disable <query_id> --note "<why>"` (audited; `enable` brings it back).
* All of GDELT: set the source off (`UPDATE news_sources SET enabled = false WHERE source_id = 'gdelt'`;
  the next cycle asks nothing). An existing row is never switched back on by the code.
* Never poll GDELT by hand with `curl` or in a test: use `news discovery run --force --class MACRO` for a
  single deliberate check. The guard allows only `api.gdeltproject.org`, one request every 5 seconds.

## 4. Leads and research candidates

* Everything found has the flag `DISCOVERY`; what an AI's queries found also has `RESEARCH_CANDIDATE`. They
  are items of the source `gdelt` (aggregator, metadata only) and are **never** turned into events,
  chart markers, live messages or evidence for a model. `news doctor` fails if an event has a lead as its
  primary source: if it does, that is a defect to report, not data to fix by hand.
* A flood of AI queries: `news discovery list` shows `[AI]` rows; at most ten may be active. Disable the
  noisy ones with a note.

## 5. After GDELT is back

Nothing to repair. Items are keyed by link, so what was missed is found by the next run inside each query's
look-back (up to three days for the longest); older stories are simply not discovered.
