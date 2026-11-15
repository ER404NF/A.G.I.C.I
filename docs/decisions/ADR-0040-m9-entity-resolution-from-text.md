# ADR-0040 --- M9 entity resolution from text

Status: Accepted

Date: 2026-10-19

## Context

M9.19 orders the evidence that ties text to a company: an explicit source identifier, then a canonical
alias registry, then a context-qualified symbol, then an NER candidate, then manual or AI review. It
forbids the shortcut ("never map ambiguous tokens such as `CAT` directly to a stock") and asks that
aliases carry effective dates. Until now only the first rung existed (the filing bridge's CIK) beside a
person's own correction (ADR-0037). Publisher items (the Fed, the ECB; later KAP and GDELT) name
companies in their headlines and nothing read them.

## Source requirements

`spec/milestones/M09.md` M9.19, M9.33 (`entity_aliases`), M9.42 step 22; ADR-0029, ADR-0035, ADR-0037.

## Decision

1. **A pure resolver.** `entity_resolver.resolve(text, aliases, symbols, day)` reads no database and no
   clock. Two rungs exist: a name in the alias registry (`ALIAS_REGISTRY`) and a symbol with its market
   named (`CONTEXT_QUALIFIED_SYMBOL`). The NER and review rungs are not built.
2. **A doubt is a refusal, never a guess.** A bare ticker-shaped token ("CAT", "$CAT") is never a
   company and is reported as a rejection. A name registered to more than one entity that day links
   none of them. A name marked `ambiguous` (an ordinary word such as "Target") links only when something
   else in the same text names the same entity: a plain name of it, or a symbol-with-market whose
   instrument belonged to that company that day. A one-word name must be written as it was registered
   ("Apple", not "apple"). Names and symbols are matched on whole words, and only on the days they
   applied (both ends inclusive).
3. **A symbol is qualified only by a market.** `(NASDAQ: ACME)`, `NASDAQ:ACME`, `(XNAS: ACME)` and the
   market's full name all count, resolved against the listing symbols in the instrument records and
   the market's acronym, MIC, operating MIC and name. A symbol on the wrong market, outside its days,
   or shared by two instruments on one market links nothing.
4. **`entity_aliases` is a registry a person keeps, with a basis and dates.** A row has an entity (an
   issuer or an instrument), the name, a kind (legal name, trade name, former name, abbreviation),
   `valid_from` (required) and `valid_to`, an `ambiguous` flag and a `basis` saying where the name
   comes from. It is never deleted; ending a name sets its last day. Adding and ending are audited
   (`news.alias_added`, `news.alias_retired`) in the same transaction. **The registry refuses the `CAT`
   mistake itself:** a short run of capitals is the shape of a ticker, so it cannot be registered as a
   plain name, only as `ambiguous`.
5. **The day a name applies on is the day the event happened** (the item's published time, or the day it
   was first seen if the publisher gave none), not the day the resolver runs and not the day this app
   first saw it.
6. **Only the item's first version is read** (its first headline and summary): what was knowable when the
   event became available. A later edit retypes and relinks nothing, as for classification (ADR-0036).
7. **A link read from text is as old as its own row, not as old as the event.** This amends ADR-0035:
   `CONTEXT_QUALIFIED_SYMBOL`, which ADR-0035 listed among the exact rules whose links are as old as the
   event, joins `ALIAS_REGISTRY` in being dated by `created_at`. The registry may have learned the name
   after the event was published; running the resolver over history after adding a name therefore ties
   the old events from now on, and every past view and the replay stay as they were. Only
   `EXPLICIT_SOURCE_ID` and `CANONICAL_REGISTRY` (an identifier the event carried; the issuer
   registry's relation) are as old as the event. No existing link used `CONTEXT_QUALIFIED_SYMBOL`.
   `created_at` is never earlier than the event was known.
8. **`news resolve` writes the links and is safe to repeat.** An entity already linked to an event
   (live or retracted) is left alone, so a person's retraction is never undone and a person's own link
   is never doubled. Events made from derived sources (the SEC filing bridge) are not read. A
   rejection (a bare ticker, a name of several, an ambiguous name alone) is counted and reported, not
   stored.
9. **`news doctor` checks it.** FAIL when an `ALIAS_REGISTRY` link has no alias that explains it by then
   (the name must exist and have been registered no later than the link), when a symbol link's symbol is
   not one the instrument records hold, when a text-derived link predates its event, or when the
   resolver, run on fixtures, links a bare ticker or an ambiguous name alone, or fails to link a
   registered name or a qualified symbol, or matches a name before its first day. WARN when a name is
   registered to more than one entity on the same day.

## Alternatives considered

* Link on the ticker alone. Rejected: it is the mistake M9.19 names.
* Date text-derived links by the event, like the filing bridge's. Rejected: it would let a name learned
  today appear in a view of last year (look-ahead).
* An NER model now. Not built: there is no validated model, and a candidate that nobody reviewed is not
  a link (the method `NER_CANDIDATE` stays reserved).
* Generate aliases from issuer legal names or by stripping "Inc.". Rejected: short forms ("Target",
  "Block") are ordinary words, and a registry must say so.

## Consequences

The registry starts empty: no company is recognised in text until a person adds names. Most current
feed items (central banks) name no listed company, so the first effects will be seen once KAP, GDELT
or a company-news source exists. A name ended with `retire` keeps the links it made until a person
retracts them. A one-word name in capitals-only headlines (`ACME RAISES OUTLOOK`) is missed on purpose.
Corroboration for an ambiguous instrument name uses the instrument's own evidence and its issuers; an
issuer's ambiguous name is backed by its instrument's symbol, but not the reverse.

## Security/risk impact

Headline text is untrusted input to a pure function that returns links the owner can retract; nothing
in the text reaches SQL or a model. Alias changes are audited. The AI has no authority here (it neither
adds names nor links).

## Migration/rollback

`a1c3e5f70019` adds `entity_aliases` and widens the link-method CHECK. Downgrade deletes links made
by `ALIAS_REGISTRY` (they cannot exist under the narrower list), then restores the list and drops the
table.

## Revisit trigger

An NER or classifier rung; a source that names companies (KAP, GDELT, a company-news feed); a need to
back an ambiguous instrument name by its issuer's name; or an alias registry too large to scan per event.

## Verification sources

`spec/milestones/M09.md` M9.19, M9.33, M9.42; `tests/unit/news/test_entity_resolver.py` (31),
`tests/integration/test_news_entity_resolution_postgres.py` (27), `apps/web` events panel test; a live
run against the real Fed and ECB feeds in a scratch schema (6 enforcement-action events tied to an
invented issuer by the phrase "Federal Reserve Board", 4 events naming the bare token "FOMC" refused,
a second run adding nothing).
