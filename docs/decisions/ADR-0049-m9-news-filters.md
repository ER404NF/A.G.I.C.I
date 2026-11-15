# ADR-0049 --- M9 News filters by instrument, watchlist, event type, market and country

Status: Accepted

Date: 2026-10-19

## Context

M9.26 lists the News UI's required filters (search, instrument, watchlist, portfolio, source,
official-only, event type, country/market, date/time, language, corrections/retractions) and the card
(headline, source, published time, first observed time, linked instruments, event classification,
correction badge, source link). The page had search, source, official-only and changed-after-publishing;
`GET /news` already took language and an observed-at window. An item is not tied to a company: an
**event** is (ADR-0028, ADR-0040), and an item reaches a company only as the primary source of an event.

## Source requirements

`spec/milestones/M09.md` M9.26, M9.14 (point in time), M9.36 (`GET /api/v1/news`).

## Decision

1. **Five filters go through the event an item is the primary source of:** `instrument_id`,
   `watchlist_id`, `event_type`, `market` (a MIC) and `country` (two letters). An item that is not an event
   has no company, instrument or market, so it is **not** in these views (and the page says so beside the
   filters) rather than shown unfiltered. They combine by all having to hold, and with the others.
2. **The ties are the instrument page's:** an event linked to the instrument, or to an issuer that issued
   it on the day of the event (`linked`, `linked_through_issuer_of`). An instrument that was merged into
   another is found by either id (a retired id means its canonical one, and the events tied to a retired
   listing count). `market` and `country` read the venue an instrument is primarily listed on, directly or
   through the issuer's instrument on that day (`linked_to_venue`).
3. **Every one is a point-in-time view.** With `as_of`, a link a person or the text matcher made later is
   not there earlier, a link retracted later is still there before its retraction, and the type is as old
   as the event (the same link-visibility rule as the events API, ADR-0035).
4. **A watchlist is the owner's own.** One that does not exist, or belongs to someone else, is a 404 (not
   an empty list, which would say it exists); an empty watchlist matches nothing. The instruments of a
   watchlist are expanded through the merge redirects.
5. **What is not valid is refused:** an event type outside the taxonomy, a malformed MIC or country, an
   unknown instrument or a malformed id are 422 or 404, never ignored.
6. **The item carries what its event is tied to** (`entities`: type, name, issuer id, instrument id,
   method), as known at the moment asked about, so the card can say what a headline is about
   ("linked instruments", M9.26) and link the instrument's page. An item that is not an event, and an
   event with no tie yet, has none; a past view shows only the ties that existed then. The detail of an
   item carries the same.
7. **The page** puts the new filters behind "More filters" (instrument through the same search combobox as
   the header, chosen for the filter instead of opening the page; the user's watchlists; the 27 event
   types; markets and countries from the venue list; a language with a few suggestions; and a window of when
   this app first saw an item). Times are typed and read as UTC, like every time on the page. The toggle is
   disabled while any filter in the panel is set, so a filter in effect is never hidden; "Clear filters"
   resets all. A source or market with a long name no longer makes the page scroll sideways on a phone
   (found by looking at it; an e2e test holds it).
8. **Not built:** the portfolio filter (there is no portfolio yet) and filters for what an item
   discovered by GDELT is "about" (leads are never events, ADR-0048, so they are in none of these views).

## Alternatives considered

* Filtering items by text for a company name. Rejected: that is the entity resolver's job, done once and
  recorded with how it knows (ADR-0040), and it would put a name match in place of a decision.
* Showing items that are not events when an instrument is chosen. Rejected: it would claim a tie that
  does not exist.
* Free-text market and country fields. Rejected: the venue list exists and a typo would silently match
  nothing.
* A separate "leads" filter. Deferred with the leads page.

## Consequences

An instrument page's events and the News feed now agree on what is "about" an instrument. The filters are
only as good as the event pipeline: an item the headline rules do not type, or whose company the registry
does not know, is invisible to them (the "not an event" note says so). Most headlines are untyped today
(28 of 90 typed in the live run), so these views are narrow until typing and the alias registry grow.

## Security/risk impact

Read-only and owner-only. A watchlist id is checked against its owner. Filter values are bound
parameters (patterns restrict a MIC and a country), and the page sends only values it chose from its own
lists or typed into a field with a stated meaning.

## Migration/rollback

No schema change; the contract (`openapi.json`, `schema.d.ts`) gained five query parameters and
`entities` on items.

## Revisit trigger

A portfolio concept; headline typing or the registry covering most items; a filter by more than one
instrument or event type at once; a count beside each filter choice; a page for leads and research
candidates.

## Verification sources

`spec/milestones/M09.md` M9.26; `tests/integration/test_news_filters_postgres.py` (12: each filter, the
untyped item in none of them, combinations, the watchlist's owner, refusals, every filter as of a moment
and across a retraction, a merged instrument and a direct link, entities then and now, paging by
cursor); `features/news/components/news-filters.test.tsx` and the e2e journeys in `e2e/news.spec.ts`
(including the phone-width one and the accessibility check with the panel open).
