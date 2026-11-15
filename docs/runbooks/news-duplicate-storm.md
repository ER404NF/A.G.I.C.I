# Runbook: a storm of duplicate or near-duplicate news

Many items that say the same thing arrive at once: a wire story repeated by a dozen outlets, one
feed re-publishing its whole archive with new ids, or a burst of template headlines ("... announces
enforcement action against ..."). Nothing here deletes anything; the aim is to tell **a repeat from
a real second event** and to stop a bad feed from drowning the page.

## 1. Look at it

```
trading-platform news duplicates --hours 24 --possible
```

It compares publishers' items first seen in the window (the SEC filing bridge's items are left out)
and only reports:

* **a group** is items every pair of which is certainly the same story (same figures, same names,
  headlines at least 80% alike once a wire dateline or publisher name is dropped, inside 48 hours,
  from different sources, about the same company when it is known);
* **a doubtful pair** looks alike but something holds it back: a headline in capitals, one name or
  figure on one side only, fewer than four words, the company known for one side only, or text
  60-80% alike. The reason is printed.

Neither changes a stored item or event. `news duplicates --json` gives the same report for a script.

## 2. Which kind of storm is it?

| It looks like | What it is | What to do |
| --- | --- | --- |
| a group of items from **several sources**, minutes apart | syndication: one story told many times | nothing is wrong; each item stays its own event for now (`source_count` is 1 until events can be merged). Do not delete or retract anything |
| many items from **one source** in one run, none grouped | a feed re-publishing under new ids, or a real burst | step 3 |
| many headlines that share all their words and differ in one name or figure | a template ("... against Smith", "... against Jones"), which are **different events** | nothing; the report refuses to group them. If it did group some, see `event-false-merge.md` |
| a group you do not believe | a false group | `event-false-merge.md` |

## 3. One source flooding

The collector already refuses to store the same item twice from one source (publisher item id, then
canonical URL, then payload hash, then normalized title), so a flood means new ids or new URLs.

1. Find it:
   ```
   trading-platform news sources list
   trading-platform news find --source <source id> --limit 50
   ```
   and the trail of the runs:
   ```sql
   SELECT started_at, outcome, items_seen, items_new, items_revised
   FROM news_ingestion_runs WHERE source_id = '<source id>' ORDER BY started_at DESC LIMIT 30;
   ```
2. Read the headlines. If they are the same story under new ids, the feed changed how it numbers
   items: that is `news-parser-breakage.md`.
3. To stop adding to it, set `enabled: false` for that source in `config/news_sources.yaml` and run
   `news sources sync`. Items already stored stay (they are observations); they are never deleted.
4. If the volume is real (a burst of releases), do nothing: the collector's rate limits are not the
   problem and polling less will only delay when the system learns of them.

## 4. What this does not do

Nothing merges or splits events yet (M9.17 asks for audited merge/split actions; they are not
built). A repeat therefore stays a separate event with its own markers on the chart; the report is
how you find them. Do not edit rows to "merge" them: events are append-only evidence.
