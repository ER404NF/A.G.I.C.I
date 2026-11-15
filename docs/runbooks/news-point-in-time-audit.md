# Runbook: auditing news and events for look-ahead

A look-ahead leak is any answer to "what was known at T" that was shaped by something known only
after T. For news the ways to leak are: an item first seen later, a headline or status that was
corrected later, an event or link that was made later. This is how to check, and where the guards live
(ADR-0029, ADR-0033, ADR-0035).

## 1. Ask the same question two ways

For an item and an event, read it as of a moment and read it now:

```text
GET /api/v1/news?as_of=2026-10-19T12:10:00Z
GET /api/v1/news
GET /api/v1/news/{news_id}?as_of=2026-10-19T12:10:00Z
GET /api/v1/events?as_of=2026-10-19T12:10:00Z
GET /api/v1/events/{event_id}?as_of=...
GET /api/v1/events/{event_id}/sources?as_of=...
GET /api/v1/instruments/{instrument_id}/events?as_of=...
```

`as_of` alone means point in time (a time zone is required). In the past view:

* an item first observed after `as_of` is absent (404 for its detail), and the headline, status,
  version number and "last seen" are those of the latest version observed by then;
* an event first public after `as_of` is absent, and so is an item or a link that did not yet exist;
* a link retracted after `as_of` is still there, one retracted before it is not.

If the past view shows a later headline, a later status, a correction note, a link added later, or a
retraction that had not happened, that is a leak. Stop and report the exact request.

## 2. Check what the stored data says

```text
trading-platform news doctor
```

These lines must be `PASS`: `first-observed semantics` (first sight is written once and never later
than any version), `revision chains`, `events and their items` (no event known before its first item),
`entity resolution`, `corrections/retractions`, and `anti-lookahead`. A `FAIL` names a count and
examples. To look yourself:

```sql
-- an item's first sight must be its first version's time, and versions must not go backwards
SELECT i.news_id, i.first_observed_at, r.observed_at
FROM news_items i JOIN news_revisions r ON r.news_id = i.news_id AND r.revision_number = 1
WHERE r.observed_at <> i.first_observed_at;

-- an event cannot be public before the first item about it
SELECT e.event_id FROM market_events e
WHERE e.first_public_observed_at < (SELECT min(i.first_observed_at)
  FROM market_event_news j JOIN news_items i ON i.news_id = j.news_id WHERE j.event_id = e.event_id);
```

## 3. Know the two moments

* `published_at` is the **publisher's claim** and is not when this app knew. Research uses
  `first_observed_at` (items), `first_public_observed_at` (events) and the link's own existence time.
* An exact-rule link (a CIK the filing carries, the issuer registry) is as old as its event; a link a
  person made (`MANUAL_REVIEW`) is as old as its row. A filing imported in bulk is knowable only from
  the import (ADR-0029): that is a stated limit, not a leak.

## 4. Where the guards are

* items: `to_item_out(known=...)` in `api/routes/news.py` and the latest-version-by-then join in the
  list; versions in `news/ingestion.py` (a revision per change, first sight written once).
* events and links: `news/event_queries.py` (`_link_visible`, `known_versions`, `fill`).
* tests that fail if a guard is removed: `test_a_point_in_time_read_serves_the_version_known_then_not_the_latest`,
  `test_a_past_view_shows_the_version_of_the_item_that_existed_then`,
  `test_a_link_a_person_made_later_is_not_part_of_an_earlier_view`,
  `test_a_retracted_link_leaves_the_present_stays_in_a_past_view_and_is_not_recreated`.

## 5. When you find one

Reproduce it with a test first (a past view that shows something later), fix the read path, then break
the fix once to prove the test catches it. Do not repair the data to match the answer: the history is
the evidence.
