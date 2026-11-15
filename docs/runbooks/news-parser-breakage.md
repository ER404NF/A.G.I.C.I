# Runbook: a feed answers but cannot be read (`PARSER_BROKEN`)

The feed answered with a 200 and bytes this system refuses or cannot read. Nothing from that poll was
stored; the rest of the pipeline is unaffected.

## 1. Confirm what kind of failure it is

```text
trading-platform news sources list
```

```sql
SELECT started_at, outcome, http_status, error, payload_sha256
FROM news_ingestion_runs
WHERE source_id = 'ecb_press' AND outcome = 'PARSE_FAILED'
ORDER BY started_at DESC LIMIT 10;
```

The error text says which refusal it was:

* **"this is a web page, not a feed"**: the bytes start like HTML. Almost always a block, challenge or
  error page served with a 200. Not a parser bug: the publisher is not giving us the feed. See
  `news-rate-limit.md` and `news-source-outage.md`.
* **a document that declares entities**: refused on purpose (no entity expansion, M8.92). If a real
  publisher starts declaring entities, that is a decision to take, not a switch to flip.
* **larger than the size limit** (8 MiB): the feed grew, or it is not the feed.
* **not well-formed XML / not RSS, Atom or RDF**: the publisher changed the format.

## 2. Look at the bytes

A failed poll stores only the SHA-256 of what it could not read, not the bytes. Fetch the URL once,
by hand, with the same user agent as `config/news_sources.yaml` and look at the first lines:

```text
curl -s -A "<the user_agent from the file>" https://www.federalreserve.gov/feeds/press_all.xml | head -40
```

One request, not a loop. If it returns an "Access Denied" page, stop: that is a refusal and every
further request makes it worse.

## 3. Fix a real format change

1. Save the new shape as a fixture in `apps/api/tests/unit/news/test_feeds.py` (keep it small).
2. Write the failing test first, then change `apps/api/src/trading_platform/news/feeds.py`.
3. Keep the parser distrustful: a size cap, no entities, no network, one bad entry never costs the rest
   of the feed, an entry without a title is skipped and counted, never invented.
4. Run `news poll --source <id>` once. The feed should go `HEALTHY` with items read.

## 4. What is not lost

A parse failure stores no item, so there is nothing half-written to clean up. Items the feed carried
during the failure are read on the next successful poll as long as they are still in the feed's window;
older ones are not recoverable (see `news-source-outage.md`).

## 5. Text that looks wrong rather than failing

If the feed parses but text looks wrong (for example a stray `&#39;`), that is a decoding bug, not a
breakage: add a real example to `test_feeds.py`, fix `_plain` or `_entities` in `feeds.py`, and note
that items stored before the fix will read as changed on their next poll.
