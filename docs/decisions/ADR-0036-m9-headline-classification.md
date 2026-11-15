# ADR-0036 --- M9 deterministic classification of publisher items into events

Status: Accepted

Date: 2026-10-19

## Context

M9.20 gives the taxonomy and the order of trust: a source-native structured type, then deterministic
rules, then a validated classifier, then an LLM. M9.6 lists central bank and macro releases as events
(rate decisions, minutes, speeches, inflation, labor). The feeds that M9 reads carry a headline and
sometimes a feed that is itself about one kind of thing, and nothing more: no structured type field.
Without events, a central bank decision is only a line in the headline list and cannot be filtered,
linked or marked on a chart.

## Source requirements

`spec/milestones/M09.md` M9.6, M9.10, M9.12, M9.14, M9.20, M9.32, M9.42 (23, 24).

## Decision

1. **Two rungs exist and nothing above them.** A feed may declare ``default_event_type`` in
   `config/news_sources.yaml` when the feed is itself about one kind of item (the Fed's speeches and
   testimony feeds, BLS's CPI and employment-situation feeds). Otherwise a narrow headline rule, tied to
   one `source_id`, decides. A validated classifier and an LLM are not built and nothing pretends they
   are.
2. **Rules are read off real headlines and kept narrow.** Each is a pattern for one source with an id
   (`fed.fomc_statement`, `fed.fomc_minutes`, `fed.discount_rate_minutes`, `fed.enforcement_action`,
   `ecb.meeting_account`, `ecb.statistical_release`). The tests run them over real headlines from the
   live feeds, and over headlines that must NOT match (near misses and other sources').
3. **An item no rule supports is left untyped.** `OTHER` is a member of the taxonomy but is never a
   fallback: an event of unknown kind would be noise in every event filter. Two rules that disagree on
   one headline type nothing.
4. **The feed outranks a headline rule, and a disagreement is written down.** The rule text becomes
   `feed_default:X; headline rule R says Y` rather than losing Y (M9.20: disagreement is recorded, not
   substituted).
5. **Confidence is a category.** A type from a primary source's own feed structure is
   `STRUCTURED_PRIMARY`; from anyone else's feed, `REPORTED`; from a headline rule, `INFERRED`.
6. **The type comes from the item's first version, never from a later edit,** so an event's type is a
   function of what was knowable when it became available. A corrected headline does not retype an
   event, and an item untyped at first sight is not typed because it was later rewritten into a
   matching headline.
7. **One typed item is one event, available from the moment the item was first seen.** Items of several
   publishers about one real-world event are not merged (clustering, M9.17, is not built), so
   `source_count` is 1. An item is the primary source of at most one event (a unique index), and the
   news feed shows that event's type on the item.
8. **Provenance is stored.** `market_events.classification_rule` and `taxonomy_version` say how the type
   was decided and under which taxonomy; the SEC bridge writes `sec.form_type`.
9. **The API publishes the taxonomy.** `event_type` on the events routes is the taxonomy enum, so an
   unknown type is a 422 and the generated client type lists every type; the UI's label table is typed
   against it, so a type added without a label is a compile error.
10. **Fed testimony is typed `CENTRAL_BANK_SPEECH`.** It is a public statement by an official and the
    taxonomy has no testimony type; the rule text says `feed_default`, so it can be re-typed later.

## Alternatives considered

* Classify everything, with `OTHER` for the rest. Rejected: an event feed full of `OTHER` hides the
  signal, and "other" is not a fact about the world.
* Keyword scoring over headline and summary. Rejected for v1: not reproducible by reading a rule, and
  a wrong match is silent. A validated classifier is the next rung and needs its own evaluation.
* Take the type from the latest headline. Rejected: a point-in-time view would then show a type that
  depended on text first seen later.

## Consequences

Most headlines stay untyped: in a live run over the Fed and ECB feeds, 62 of 90 items were typed
(4 rate decisions, 10 minutes, 30 speeches or testimony, 6 legal or regulatory actions, 12 statistical
releases) and 28 were not (ECB speeches and interviews, Fed approvals and rulemaking, and others). A new
rule is added from real headlines with a test, and `news classify` types the items it now matches.
Rules can mistype; the rule id on every event is how a wrong one is found.

## Security/risk impact

Pattern matching on feed text with fixed patterns, no network, no execution of feed content. A headline
cannot create a type outside the taxonomy.

## Migration/rollback

`a1c3e5f70016` adds the two provenance columns (and labels the filing events); `a1c3e5f70017` adds the
one-event-per-primary-item index. Both are reversible; rolling back loses the provenance, not the
events.

## Revisit trigger

A feed that publishes a structured category; ECB speeches or Fed rulemaking becoming worth typing; a
validated classifier; or clustering, which will make an event several items.

## Verification sources

`spec/milestones/M09.md` M9.20; `apps/api/tests/unit/news/test_classification.py` (real headlines),
`apps/api/tests/integration/test_news_event_typing_postgres.py`; a live run of the real `news poll` and
`news classify` over the Fed and ECB feeds.
