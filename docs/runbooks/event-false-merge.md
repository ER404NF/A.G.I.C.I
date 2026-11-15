# Runbook: two different events were reported as one (a false merge)

The costly mistake in clustering is to call two different stories one. Nothing in the system merges
events today, so a false merge can only be a **false group in the report** (`news duplicates`) or,
later, a person's merge action. The design prefers under-clustering for this reason, and every
false group is turned into a permanent test before it is fixed.

## 1. Confirm what you saw

```
trading-platform news duplicates --hours <window> --json
```

Copy the two items' ids, sources, first-observed times and headlines. Then check the stored events:

```
trading-platform news find --q "<words from the headline>"
```

Each item should be its own event (`GET /api/v1/events/{event_id}`), with its own sources and links.
Nothing was merged: an event is never edited by the report.

## 2. Say why the two are different

Pick the fact that tells them apart; it names the gate that should have refused:

| Different in | Gate that should refuse | Where |
| --- | --- | --- |
| the company or instrument the events are tied to | tied to different companies | `duplicates.py` `_gate` (needs the links; run `news resolve` first) |
| the type of event | different event types | `_gate` |
| the day (more than 48 hours apart) | the time gate | `_gate` |
| a figure ($5.1 billion against $5.2 billion) | the figures differ | `_judge` |
| a proper name | different names | `_judge` |
| only the publisher (same source) | same source | `_gate` |

If none of them applies, the headlines are not a duplicate in a way the gates can see: say that in
step 4 rather than lowering a threshold.

## 3. Reproduce it as a labelled case

Add the pair to `PAIR_CASES` in `news/regression_corpus.py` with the verdict a person would give
(`DISTINCT` or `POSSIBLE`), why, and the phrase the reason must contain, using invented companies
and wording that has the same shape. Run:

```
uv run pytest tests/unit/news/test_duplicates.py -k corpus
trading-platform news doctor
```

The case must fail first: `FALSE MERGE in '<name>'` leads the doctor's report.

## 4. Fix it

* Fix the gate, not the threshold: a threshold move that cures one pair loosens every other. The
  thresholds (0.8 and 0.6), the 48-hour gate, the four-word floor and the closed list of publisher
  names are in `duplicates.py` and `similarity.py`; changing one needs an ADR amendment (ADR-0045).
* A publisher suffix stripped that was a clause (the list of wires is closed on purpose) means the
  name should come off `WIRES`.
* Re-run the corpus, the unit tests and `news doctor`; then `news duplicates` over the real window
  and check the pair is no longer a group.

## 5. When merging exists (not yet)

Merge, split and change-primary-source are audited actions (M9.17) and are not built. When they are,
a wrong merge is undone with a split that is audited the same way; nothing is deleted. Until then
there is nothing to undo: only the report was wrong, and it has no effect on stored events, chart
markers, the AI evidence document or any decision.
