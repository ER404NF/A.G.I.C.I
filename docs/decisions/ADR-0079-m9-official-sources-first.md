# ADR-0079 --- M9: official sources come first, publishers second, discovery last

Status: Accepted (recorded by the foundation closeout, 2026-11-03, for behavior built in M9)

Date: 2026-11-03

## Context

M9.43 names this ADR. Market-moving news is only trustworthy in proportion to its source: a regulator's
filing or a central bank's release is the primary record; a publisher repeats it; a search engine (GDELT) only
points at it. The collector had to be built so that this order is not a convention but the way it behaves.

## Source requirements

`spec/milestones/M09.md` M9.1-M9.12 (source classes), M9.37 (fetch reliability), M9.42 steps 12-19; related:
ADR-0021 (M8 regulatory source of truth), ADR-0048 (GDELT discovery, not authority).

## Decision

1. Every source in `config/news_sources.yaml` has an `authority_class` (`PRIMARY_CENTRAL_BANK` for the Federal
   Reserve and ECB feeds, `PRIMARY_STATISTICS` for BLS, and so on; SEC filings enter through the filing
   bridge). Primary sources (BLS is parked until the owner decides) are polled **before** publishers, publishers before discovery; within a
   class the longest-waiting source goes first (`SC 'test_a_cycle_polls_official_sources_first_and_spaces_requests_to_one_host'`,
   `DI 'test_the_priorities_follow_the_spec'`).
2. The feed marks official items as such (`test_the_feed_is_newest_first_and_marks_official_sources`), and an
   official item is the **primary** source of an event; a discovered or syndicated item can only add evidence
   (`test_a_story_told_by_three_publishers_is_one_group_and_the_site_is_evidence`,
   `test_one_item_cannot_be_the_primary_source_of_two_events`).
3. GDELT results are leads, never events: a found headline is never typed as an event, and research queries run
   last and one at a time (`test_a_found_headline_is_never_typed_even_if_a_feed_is_configured_for_its_address`,
   `test_research_runs_last_and_one_at_a_time`).
4. The time that counts is ours: a publisher's or GDELT's claimed time is kept as a claim and the first
   observation is the time of record (ADR-0029).

## Alternatives considered

* Treat all sources alike and rank by recency: lets an unverified headline outrank the filing it repeats.
* Let GDELT create events directly: a search index is not a primary record.

## Consequences

An official feed that is down delays its events, and the delay is visible (source health); it is not papered
over by a publisher's copy. The KAP adapter (CLOSEOUT 09-03) will enter as an official source when it exists.

## Security/risk impact

None beyond the untrusted-content rules of ADR-0043.

## Migration/rollback

No change; this records existing behavior.

## Revisit trigger

A new source class; an official source that publishes through a publisher only.

## Verification sources

The tests named above (`docs/evidence/M09-gate.md`); `config/news_sources.yaml`.
