# Runbook: a news item was corrected, retracted or removed by its source

A publisher withdrew or corrected a story that is already in the feed. The collector will not notice:
a feed that stops listing an item has only rolled it off, and an edited headline is recorded as an
"update", not a correction (ADR-0033). A person records it, with a reason. Nothing is deleted: the
original claim stays, with the time we first saw it, and the retraction is a new version with its own
time.

## 1. Check it is real

Open the source's own page for the item (the card's headline links to it) or its corrections notice.
Note what it says and where; that goes in the note.

## 2. Find the item

```text
trading-platform news find --q "part of the headline" [--source fed_press]
```

Prints the id, when we first saw it, its status and the headline, newest first.

## 3. Record it

```text
trading-platform news mark <news_id> retracted --note "Fed removed the release; see <where>."
```

Statuses: `corrected` (the story stands, with a fix the publisher called a correction), `retracted`
(the publisher withdrew it), `deleted-at-source` (the page is gone and no notice says why). A note is
required. The command refuses an unknown id, a repeat of the current status, and a time earlier than
the latest version.

## 4. Check what it did

The News page shows the status chip on the card, and the item's details list every version: the
original as the feed first showed it, then the recorded change with "recorded by a person" and your
note. The API shows the same:

```text
GET /api/v1/news/{news_id}
GET /api/v1/news/{news_id}?as_of=2026-10-19T12:10:00Z   (what was knowable then: no retraction yet)
```

A research view as of a time before you recorded it still shows the item as active. That is intended:
it is when this system could have known.

## 5. Undo a mistake

```text
trading-platform news mark <news_id> restored --note "Wrong item; recorded in error."
```

This adds a version that returns the item to what the feed alone says. The mistaken record stays in
the history; nothing is erased. If the wrong item was marked, restore it and mark the right one.

## If something looks wrong

* A past view shows a later headline or status: that is a point-in-time leak. Follow
  `point-in-time-leak-investigation.md` and report the exact request.
* The same item appears twice (two ids for one story): they are separate items; mark each.
