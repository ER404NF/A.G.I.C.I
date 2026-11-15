# Runbook: an event is linked to the wrong company or instrument (or not linked to the right one)

An event is tied to a company by an identifier the source carries and to an instrument by the issuer
registry (ADR-0034). Both can be wrong or incomplete: a registry that did not know an instrument yet, a
CIK mapped to the wrong issuer. Correct it with a note. Nothing is deleted, every change is audited,
and a view from before the correction still shows what was believed then.

## 1. Find the event and its links

```text
trading-platform news find --q "part of the headline" --source sec_filings
trading-platform news link list --news <news id>
trading-platform news link list --event <event id>
```

`link list` prints every link, **retracted ones included**: the link id, whether it is a company or an
instrument, the id, the method (`EXPLICIT_SOURCE_ID` the source's own identifier, `CANONICAL_REGISTRY`
our records, `ALIAS_REGISTRY` a registered name found in the text, `CONTEXT_QUALIFIED_SYMBOL` a symbol
with its market named in the text, `MANUAL_REVIEW` a person) and, for a retracted link, when and why.
For the two text methods, `matched_value` is the name or the symbol as it was matched.

## 2. Decide what is wrong

* **A link to the wrong entity:** retract it, then add the right one.
* **A missing link:** add it.
* **The registry is wrong** (an instrument linked to the wrong issuer, a missing issuer-instrument
  relationship): the link was explained by the registry when it was made. Fix the registry first, then
  retract the link it no longer explains (`news doctor` warns about those: "no longer explains").

Check the facts from the source, not from a name: the filing header, the CIK on the SEC page, the
listing. Never link because a name looks similar, and never choose between two instruments of one issuer
by guess: link the issuer and leave the instrument.

## 3. Correct it

```text
trading-platform news link retract <link id> --note "The CIK mapped to the wrong issuer; see <where>."
trading-platform news link add <event id> --issuer <issuer id> --note "Filing header names this company."
trading-platform news link add <event id> --instrument <instrument id> --note "Listed under this symbol on that date."
```

A note is required (and at most 1000 characters). The commands refuse an unknown event or entity, a
second live link to the same entity, a link dated before the event was known, and a retraction dated
before the link existed.

## 4. What the correction does

* The retracted link leaves the present views: the event is no longer under that company or
  instrument, and `GET /instruments/{id}/events` stops listing it.
* A view as of a moment **before** the retraction still shows the link: that is what was believed.
* The new link is available only from the moment it was added. In between, a past view shows neither.
* Running `news filings` again does **not** bring a retracted exact link back (its row is found by its
  stable id) and does not create a duplicate.

## 5. Check the record

```text
trading-platform news doctor
```

`entity resolution` must be `PASS` (a wrong CIK claim that is retracted no longer counts). Each change
also left an audit event:

```sql
SELECT occurred_at, operation, resource_id, metadata
FROM audit_events WHERE category = 'news' AND operation IN ('link_added', 'link_retracted')
ORDER BY occurred_at DESC LIMIT 20;
```

A manual link or a retraction with no audit event shows as a `WARN` ("no audit event"): it was written
around the commands, which should not happen.

## 6. If the mistake is general

A wrong registry mapping affects every event of that issuer. Fix the registry, run `news filings`
(it only adds missing links), then retract the wrong ones one by one; there is no bulk retraction on
purpose.

## 7. A link the resolver made from the text (`ALIAS_REGISTRY`, `CONTEXT_QUALIFIED_SYMBOL`)

`news resolve` ties an event to a company when its headline names one the alias registry knows, or
gives a symbol with its market (ADR-0040). A wrong tie here has one of three causes; find which before
you retract anything.

* **A name that means another company too.** `news aliases list --issuer <issuer id>` shows the name,
  the days it applied and whether it is `AMBIGUOUS`. If it is an ordinary word or another company's
  name, end it (`news aliases retire <alias id> --last-day <date> --note "..."`; the last day it
  applied, so an event on a later day no longer matches) or re-register it as `--ambiguous`, which
  makes it link only when the text also names the company another way. The registry refuses a plain
  name that looks like a ticker ("CAT"); that is deliberate.
* **A name registered to the wrong company.** Retire it, register it for the right one, and run
  `news resolve` again: it only adds links, and it never recreates one you retracted.
* **A symbol the instrument records have wrong** (a symbol still listed after it was reused). Fix the
  instrument records (see the instrument-master runbooks), not the link.

Then retract each wrong link by hand, with a note (section 3). Ending a name does **not** remove the
links it already made, on purpose: they stay on record and a past view still shows them.

`news resolve` prints what it refused and why: `BARE_SYMBOL` (a ticker-shaped token with no market named;
never a company), `NAME_OF_SEVERAL` (a name registered to more than one entity that day),
`AMBIGUOUS_NAME_ALONE` (an ambiguous name with nothing else naming the company), `SYMBOL_OF_SEVERAL`.
A refusal is the resolver doing its job: if the company really is meant, link it by hand (section 3)
after checking the source.

**A link read from text is dated by its own row, not by the event** (ADR-0040). If a name was added
today and `news resolve` tied it to last year's event, a view of last year still shows the event
unlinked, and the replay shows the link arriving today. `news doctor` fails a text link that no
registered name explains, one made before its name existed, or one older than its event.

