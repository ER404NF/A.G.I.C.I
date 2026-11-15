# ADR-0048 --- M9 GDELT discovery is a lead, not an authority

Status: Accepted

Date: 2026-10-19

## Context

M9.8 selects GDELT for "global/macroeconomic discovery, geopolitical events, company/topic discovery,
source URL discovery, coverage spikes, cross-source corroboration candidates", forbids "one unlimited
whole-market query", names query classes (PORTFOLIO, ACTIVE_CHART, WATCHLIST, MACRO, GEOPOLITICAL,
USER_SAVED, AI_RESEARCH) and a priority order (P0 official releases, P1 portfolio, P2 active chart, P3
watchlist, P4 macro, P5 exploratory AI research), and says AI research queries must never starve
official-source ingestion. M9.30 lets an AI generate discovery queries and search public sources, but
anything it finds first enters as a `RESEARCH_CANDIDATE`; M9.31 makes source content data, not
instructions. M3 already confirmed the DOC 2.0 article-list shape live (2026-09-13) and records it as
`TIER_C_OPEN_AGGREGATOR`, discovery only, no rights to the linked text.

## Source requirements

`spec/milestones/M09.md` M9.8, M9.30, M9.31, M9.33 (`news_discovery_queries`), M9.42 step 19;
`spec/milestones/M00.md` M0.19 (DOC API, article list, domain filter, de-duplication, polling interval).

## Decision

1. **A lead, never an authority.** What GDELT returns becomes a news item of the source `gdelt`
   (authority class `NEWS_AGGREGATOR`, metadata only), flagged `DISCOVERY` and `DISCOVERY_<class>`. It is
   **never typed into a market event** (`event_typing` skips discovery sources, `DISCOVERY_SOURCE_IDS`),
   so a chart marker, a live message, an outcome study or an AI evidence package never rests on it. The
   doctor fails if an event has a discovery item as its primary source.
2. **Queries are rows, not code** (`news_discovery_queries`, migration `a1c3e5f70021`): class, terms,
   optional domain, look-back, size, interval, origin (PERSON or AI), note, and a switched-off time. Never
   deleted; each addition and each switch is audited (`news.discovery_query_added`,
   `news.discovery_query_changed`). The same question in the same class is one row (the database keeps
   `NULLS NOT DISTINCT`).
3. **No query can ask for everything.** The terms must name something in particular (not only "news",
   "market", "stocks", "world" and the like), are 3 to 200 characters of words, quotes and brackets, with
   quotes and brackets closed. **Operators are not typed into the terms** (anything with `:` is refused):
   the domain filter is a field, validated as a host name and added by the code, so a query cannot widen
   itself. The look-back is a closed list (15 minutes, 1, 6, 24 hours, 3 days), the size is 1 to 250 (GDELT's
   own ceiling) and a query runs at most every 15 minutes (GDELT updates that often). The database repeats
   the numeric and list limits as CHECK constraints.
4. **An AI may add research queries only**, of the class `AI_RESEARCH`, at most ten active, at most 50
   articles, at most 24 hours back and at most once an hour each. The database refuses an AI-origin query
   of any other class. What those queries find is also flagged `RESEARCH_CANDIDATE`: a candidate for a
   person to look at, not a fact, a feature or a trade. (An item already known from a higher class keeps
   its first flags: it was not discovered by the AI.)
5. **Priorities.** PORTFOLIO 1, ACTIVE_CHART 2, WATCHLIST 3, USER_SAVED 3, MACRO 4, GEOPOLITICAL 4,
   AI_RESEARCH 5 (the spec leaves USER_SAVED and GEOPOLITICAL unranked; a person's saved query ranks with
   the watchlist and a geopolitical one with macro). P0, the official releases, are the existing
   scheduler's feeds.
6. **Official ingestion is never starved.** In every poll cycle the official feeds are asked first and
   discovery after (`news poll` runs both; `--source <feed>` runs only that feed; `--source gdelt` only
   discovery). Discovery runs at most six queries a cycle, highest class first (never-run, then
   longest-waiting within a class), research at most one a cycle and last, so it cannot take a slot a
   higher class needs; 5 seconds between two requests to the host; and a two-minute budget, after which
   the rest wait for the next cycle. Each query is tried once per cycle: a rate limit opens that query's
   circuit for as long as GDELT asked and is not waited out inside the cycle.
7. **One question, one cursor.** The request URL is the key: each query has its own conditional-request
   validators, circuit breaker and ingestion-run history in the existing tables, so a refused or broken
   query stops only itself, and the raw observation's fetched URL records the question that found a link
   ("GDELT query metadata", M0.19.1).
8. **Reading an answer defensively.** The parser accepts the confirmed shape (an object with an `articles`
   list), counts and drops entries without a title or an `http(s)` link (a `javascript:` link is dropped), reads
   `seendate` (`YYYYMMDDTHHMMSSZ`) as UTC but only as GDELT's claim of when it first saw the link, and
   treats an answer that is not JSON (GDELT answers a refused or malformed query with a sentence) as a
   parse failure that quotes the first words. An empty object is an empty answer. The item id is a hash of
   the link, so the same link found by two queries is one item. The summary is a derived field (domain,
   language, country); the headline is the publisher's, untrusted text (M9.31) like any other.
9. **Commands:** `news discovery add|list|disable|enable|run`; `news doctor` has a `GDELT discovery` gate
   (the rules on fixtures through the real code, then the data: no event from a lead, flags in place,
   an aggregator that keeps metadata only, stored queries that still pass the rules, no more than ten
   active AI queries; a WARN with no query registered).

## Alternatives considered

* A feed entry in `news_sources.yaml` per query. Rejected: queries are added by people and an AI at run time
  and carry a class; the file is for publishers.
* The M3 provider (`GdeltNewsProvider`). Not used: it is a synchronous client without this system's fetch
  guards, breaker or evidence trail. Its confirmed response shape is the contract here.
* Typing discovery items into events when they match a headline rule. Rejected: that is how an aggregator
  would become an authority.
* Letting an AI use any class. Rejected: classes decide priority, and an AI must not outrank a person's.
* Retrying inside a cycle. Rejected: a rate limit could hold up what runs next.

## Consequences

A person can ask GDELT standing questions in classes, an AI can propose a few research ones that are
clearly labelled, and nothing found this way can become an event or crowd out the official feeds. The
doctor says WARN until a query exists. Corroboration (the same story in an official source and a lead) and
the browser view of leads are not built; a lead appears in the News feed as an item of the aggregator
source.

## Security/risk impact

Outbound requests only to `api.gdeltproject.org`, through the guarded fetcher (https only, one allowed
host, redirects revalidated, size cap, timeouts). No credential. The answer is untrusted text; a link with
a hostile scheme is dropped and a URL is canonicalized before it is stored. A query cannot carry operators
or widen itself. An AI can write rows in one class under tight limits and nothing else.

## Migration/rollback

One table. `alembic downgrade -1` drops it; items already found remain as ordinary items of the source.

## Revisit trigger

A real corpus of answers (this was built against the confirmed shape and invented fixtures; a live check is
a deliberate, rate-limited act); GDELT changing its answer or its limits; a corroboration score built on
leads; a UI for leads and candidates; the other discovery-class sources of M9.8's list ("coverage spikes")
needing counts GDELT's timeline modes give.

## Verification sources

`spec/milestones/M09.md` M9.8, M9.30; `spec/milestones/M00.md` M0.19;
`tests/unit/news/test_discovery.py`, `tests/integration/test_news_discovery_postgres.py` (queries audited,
limits in the code and the database, a cycle's order, gap, budget and cap, leads stored with flags and no
event, a bad answer or a refusal stopping only its own query, the official feeds first, the commands) and
the `GDELT discovery` tests in `tests/integration/test_news_doctor_postgres.py`.
