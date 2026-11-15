# ADR-0054 --- M10 news and calendar tools: `get_news_events`, `get_event_sources`, `get_scheduled_events`

Status: Accepted (prototype; see ADR-0051)

Date: 2026-10-20

## Context

M10.12 lists the read-only tools of registry v1; three of them read what M9 built: the events about
an instrument (`get_news_events`), the sources behind an event (`get_event_sources`) and the
calendar (`get_scheduled_events`). M10.24 says news context keeps first-observed and correction
information; M10.25 says a factual question about an event gets the primary official source first and
that the model is not left to infer authority from a brand name; M10.26-M10.27 say point-in-time is
enforced by the tool layer, never by prompt wording; M10.29-M10.30 say external text is data and
context is minimal. M9 already serves all of it: the evidence document (`agici.evidence/1`, ADR-0043),
`events_for_instrument`, `event_sources`, `list_scheduled`.

## Source requirements

`spec/milestones/M10.md` M10.12, M10.16 (hard cap on result size), M10.24-M10.27, M10.29-M10.30;
`spec/milestones/M09.md` M9.14, M9.22, M9.29, M9.31.

## Decision

1. **The tools read through M9, not around it.** `get_news_events(instrument_id, limit?)` returns the
   newest events about an instrument (linked to it, or to an issuer that issued it that day, merged
   instruments resolved) as the M9 evidence document; `get_event_sources(event_id)` the same for one
   event; `get_scheduled_events(starts_after?, starts_before?, event_type?, limit?)` the calendar. No
   query was written for the assistant, so the assistant and the API cannot disagree about what is
   "about" an instrument.
2. **The decision time belongs to the server.** It is `ToolContext.as_of` in point-in-time mode and the
   application clock otherwise. None of the three schemas has a time-of-knowledge parameter, so a model
   that adds `as_of` is rejected by the schema (`arguments.as_of: is not an allowed field`). Events
   first observed, links made, versions published, and calendar entries or revisions recorded after the
   decision time are not in a result, and a correction or retraction recorded later is invisible in an
   earlier view. The calendar's "upcoming" means after the decision time, so in a replay it means what
   was upcoming then. All three declare `honors_as_of=True`.
3. **Authorized before read.** `get_news_events` needs `news.read` and an instrument that exists;
   `get_event_sources` needs `news.read` and an event first observed by the decision time (an event
   from the future is refused, not described); `get_scheduled_events` needs `calendar.read`. Permission
   names live in `assistant/permissions.py`; the owner holds all of them (one user today).
4. **Source priority** (M10.25): items of an event are ordered primary official source, then other
   official sources (`PRIMARY_*`), then publishers, then aggregators and the rest, each group oldest
   first, and the result says so. The authority class and `is_official`/`is_primary` flags travel with
   every item, so the model never has to guess authority from a name. Ordering is done in the tool,
   on the evidence objects; the M9 contract and API are unchanged.
5. **Bounded** (M10.30, M10.16). Results have byte budgets (48 KB, 32 KB, 32 KB: inferences, to be
   tuned from telemetry). An over-budget evidence result drops the OLDEST events (the newest matter
   most), or for one event the LAST items in priority order, and the result carries
   `events_omitted_older` and `items_omitted` so the model knows it sees part of the picture; an
   over-budget calendar drops the latest entries and says `entries_omitted_for_size`. Nothing is cut
   inside a field. The executor's own size cap remains the backstop.
6. **Outside text stays under `untrusted`.** The evidence document already does this; calendar entries
   (a title, a basis, a note, a link and an issuer name, typed by a person but still text) get the
   same treatment: cleaned (control and format characters removed, length capped), instruction-like
   patterns flagged and never obeyed, and nothing else in an entry is free text (the calendar key is a
   validated slug). Everything non-text is an id, a time or a closed-list value. Times are UTC with a
   `Z` whatever zone the database session reported (found by a test: a `+07:00` offset leaked through).
7. **Citable ids.** Events and items keep `event:<id>` and `news:<id>@<revision>`; calendar entries get
   `schedule:<id>@<revision>`, so a claim about a moved meeting can cite the exact revision it read.
8. **Not built:** the other twelve tools of registry v1, a tool for macro releases (ADR-0050 has no
   assistant tool; adding one changes M10.12's list and needs its own decision), search by text, and the
   registry assembly function.

## Alternatives considered

* A new query layer for the assistant. Rejected: two definitions of "events about an instrument".
* Letting the model pass `as_of` and clamping it. Rejected: a rule the model can argue with is not a
  rule (M10.27).
* Truncating long fields to fit. Rejected: a cut sentence reads as a whole one.
* Returning the whole evidence package when large and letting the executor reject it. Rejected: the
  model would learn only that it asked for too much, not what it could have.

## Consequences

The assistant can answer "what happened to X" and "what is coming up" from the same evidence a person
sees, with provenance intact, and a replay cannot see the future through these tools. The cost is that
a tool result is only as good as event typing and the alias registry (see ADR-0049): an untyped
headline is not an event and is not returned.

## Security/risk impact

Read only. No tool takes a time, a query string or a URL from the model; ids are validated as uuids,
authorized, and passed as bound parameters by the M9 queries. Outside text cannot reach the model
outside `untrusted` and the orchestrator's fence (ADR-0053), and a hostile calendar title is flagged and
cleaned like a hostile headline.

## Migration/rollback

No schema change.

## Revisit trigger

Live use shows the byte budgets are wrong; macro releases or other M9 objects are wanted by the model;
a second user (permissions); typed events become common enough that a text search is needed.

## Verification sources

`spec/milestones/M10.md` M10.12, M10.24-M10.27; `tests/unit/assistant/test_news_tools_pure.py` (source
rank and ordering, fitting a result into its budget, the decision time);
`tests/integration/test_assistant_news_tools_postgres.py` (each tool against real PostgreSQL: the M9
evidence and its ids, outside strings under `untrusted`, limits and their edges, unknown and future ids,
permissions, the model unable to choose the time, a later correction or revision invisible in an earlier
view, source priority with an aggregator that saw it first, calendar window, type, cancelled, limit and
size handling, hostile calendar text, and the tools driven through the orchestrator as fenced data).
