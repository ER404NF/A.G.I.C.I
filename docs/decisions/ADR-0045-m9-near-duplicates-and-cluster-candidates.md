# ADR-0045 --- M9 near-duplicate detection and cluster candidates

Status: Accepted

Date: 2026-10-19

## Context

M9.16 asks for a near-duplicate baseline "without paid embeddings" (Unicode and title normalization,
token shingles, SimHash/MinHash, entity overlap, a time gate, source/syndication evidence) and says to
**prefer under-clustering to false merging**, and that two company events in the same minute are not
automatically one event. M9.17 names the candidate gates (time proximity, entity overlap, event-type
compatibility, text similarity), "then score", and lists audited manual actions (merge, split, change
primary source, correct entity link). A wire story repeated by a dozen outlets is one story; a template
headline ("... announces enforcement action against Smith" / "... against Jones") is two. The cost of
the second mistake is a real event hidden inside another.

## Source requirements

`spec/milestones/M09.md` M9.16, M9.17, M9.32 (corroboration needs it), M9.44 (`news-duplicate-storm`,
`event-false-merge`), M9.45 (near-duplicate and clustering regression gates).

## Decision

1. **Report only.** `news/duplicates.py` scores pairs of items and groups them; nothing merges, splits or
   edits a stored item or event. Merge, split and change-primary-source (audited, M9.17) are not built.
2. **Gates, cheapest and most decisive first; each can only make the verdict more cautious.** Same source
   (an edit or repeat; versions and exact dedupe handle it) -> DISTINCT. More than 48 hours apart ->
   DISTINCT (inclusive at exactly 48). Two typed events of different types -> DISTINCT. Items tied to
   different companies (both known, no overlap) -> DISTINCT. Then the text: Jaccard similarity of 3-word
   shingles of the cleaned headlines below 0.6 -> DISTINCT. Figures that differ on both sides -> DISTINCT;
   figures on one side only -> at most POSSIBLE. Proper names: differing by more than one name, or by one
   name among sets less than 0.75 alike -> DISTINCT; one stray name -> at most POSSIBLE; a headline mostly
   in capitals has no case left to read names from -> at most POSSIBLE. Fewer than four words, or the
   company known for only one side -> at most POSSIBLE. Only then: >= 0.8 with nothing capping it ->
   DUPLICATE, otherwise POSSIBLE. Time proximity alone never merges anything.
3. **Numbers and names are compared on their own.** Figures ("5.1", "0.3%") are tokens and are compared as
   a set; proper names are capitalized words that are not the first word and not function or calendar
   words (from the text with its case, after NFKC). Template headlines are nearly identical text, so the
   text similarity cannot be allowed to decide against a difference in names or figures.
4. **The headline compared is the one first seen** (revision 1), not a later edit; the SEC filing bridge's
   derived items are not compared; the window is the newest 20,000 items.
5. **Syndication is evidence, not a decision.** A wire dateline ("NEW YORK (Reuters) -") and a trailing
   publisher name are stripped before comparing and reported as evidence ("names the wire Reuters"); so
   is "the same site / different sites". A trailing name is stripped **only if it is on a closed list of
   publishers** (`WIRES`): stripping any short capitalized tail would make "... - Shares Jump" and "... -
   Shares Fall" identical.
6. **A group is a clique.** An item joins a group only if it is a DUPLICATE of every member, and two groups
   merge only if every cross pair is; edges are processed strongest first, ties by position. No chains
   (A~B and B~C does not make A~C): a chain would drift a story across days. A POSSIBLE pair is listed,
   never grouped. The result is deterministic and does not depend on the order the items are given.
7. **MinHash finds the candidates; exact Jaccard decides.** 64 seeded permutations (BLAKE2b) in 16 bands
   of 4: two items sharing a whole band are scored. Pairs at 0.8 are found with probability 0.9998 and at
   0.6 with 0.89, so a doubtful pair can be missed and a certain one almost never is. SimHash (64 bit) is
   reported as supporting evidence only. Fixed seeds, so the same headlines give the same answer on every
   machine (pinned by golden values in the tests). Each headline is prepared once per run, not once per
   pair.
8. **Labelled regression corpus** (`news/regression_corpus.py`): 22 pairs and 8 sets with invented
   companies. `news doctor` runs both gates, fails on any pair judged differently from its label, names a
   FALSE MERGE first, and checks that the verdict does not depend on the order of the pair or of the set.
9. **`news duplicates [--hours N] [--possible]`** reports the groups (and the doubtful pairs on request),
   as text or JSON, reading only.

## Amendment (2026-10-19): the text is compared once per distinct headline

A load check (ADR-0046) found the first version quadratic in template headlines: 2,000 items
("<Name> Corp reports quarterly revenue of <figure> million dollars ...", ten outlets each) took 24 s
and 600 MB, because headlines that share most of their words collide in the locality-sensitive bands
and every colliding pair of *items* was judged. Now:

* items are grouped by their cleaned headline; the text is compared once per pair of **distinct**
  headlines (`_text_screen`: the same function `_judge` uses, so the two cannot drift), and only the
  items of two headlines that could be the same story are judged one against another; items that carry
  the same headline are judged against each other (a wire story is many items and one headline);
* the candidate search stops at `MAX_CANDIDATES` (1,000,000) pairs of distinct headlines and the result
  says so (`Clusters.complete`, `news duplicates` prints it and `--json` has `complete`): a report that
  is cut short is still true, it may be missing groups, and it is never silent about it;
* every pair is held under one normalized key, so a pair is never judged or listed twice.

Measured: 2,000 items 0.7 s and 6 MB (was 24 s, 600 MB); 3,000 *distinct* template headlines, the worst
case, 3.5 s, flagged incomplete.

## Alternatives considered

* Embeddings. M9.16 says start without them; they also cannot be reproduced offline.
* Union-find / connected components. Rejected: chains (point 6).
* SimHash alone as the decision. Rejected: for headlines of ten words its distance does not separate a
  changed name from a reworded sentence; kept as evidence.
* Edit distance. Rejected: quadratic and no better at telling a name change from a rewording.
* Stripping any capitalized tail as a publisher (point 5).
* Letting the company link decide alone. Rejected: most items have no links yet; it is a gate when both
  sides have them and a cap when one does.
* Tunable thresholds in a config file. Not built: a threshold that cures one pair loosens the rest; a
  change is a code change with a new labelled case.

## Consequences

The detector under-clusters on purpose: a one-word change in a short headline is DISTINCT (with 3-word
shingles it moves three of eight), a headline in capitals is never certain, and a story told in
different words by two outlets is not found. The report is not shown in the page, the events are not
merged and `source_count` stays 1; the corroboration and original-versus-syndicated dimensions of M9.32
can now be built on the report. Template-headline floods cost time (many candidate pairs) but not
correctness: the shingle sets are prepared once and the pairs are scored on set operations only.

## Security/risk impact

Read-only; headlines are untrusted text that is tokenized and hashed, never executed or sent anywhere.
No credential, no provider and no schema change. The risk is the false merge; the design caps every
doubt at POSSIBLE and the corpus names a miss first.

## Migration/rollback

No schema change. Remove the module and the two gates (they return to NOT BUILT).

## Revisit trigger

Merge/split/primary-source admin actions (audited); showing groups in the page; a validated measure of
recall on a labelled real corpus (this one is synthetic); a language that case-folds differently (the
Turkish dotted I for KAP) or has no capitals; paid embeddings for a second opinion; thresholds revisited
once there is data from several weeks of real polling.

## Verification sources

`spec/milestones/M09.md` M9.16, M9.17, M9.44; `tests/unit/news/test_similarity.py` (79),
`tests/unit/news/test_duplicates.py` (61; the corpus, every gate and both thresholds at the boundary,
the evidence, grouping, the strongest edge first, maximal disjoint cliques over random sets, 5,000 items in
a few seconds), `tests/integration/test_news_duplicates_postgres.py` (7: the first headline, the window,
the cap, the filing bridge, the event type and companies, a retracted link, the command), the doctor
tests. Live: 90 real Fed and ECB items from three sources: no group and no doubtful pair.
