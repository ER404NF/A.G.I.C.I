# ADR-0031 --- M9 deterministic exact dedupe

Status: Accepted

Date: 2026-10-19

## Context

The same item is fetched again and again, and several publishers cover the same story. Merging too
eagerly destroys independent evidence; merging too little buries the reader in repeats.

## Source requirements

`spec/milestones/M09.md` M9.15 (URL identity and exact dedupe), M9.16 (near-duplicate baseline).

## Decision

1. **Exact identity is within one source only,** by, in order: the publisher's own item id; else the
   canonical URL, but only for an item that has no id of its own to disagree with. Two different ids
   at one URL are two items (a live blog reuses its page). Several items sharing a URL with no ids
   are not merged. Items of different sources are never the same item.
2. **Canonical URLs change as little as possible.** Scheme and host are lower-cased, a default port
   and the fragment are dropped, an international host becomes its ASCII form, credentials are
   removed and flagged, and the remaining parameters are sorted. Only a short list of known tracking
   parameters (`utm_*`, `fbclid`, `gclid`, `dclid`, `msclkid`, `yclid`, `igshid`, `mc_cid`,
   `mc_eid`, `_hsenc`, `_hsmi`) is removed: any other parameter is functional until proven
   otherwise (`ref`, `id`, `source`, `article` stay). The path is not rewritten. Only `http` and
   `https` are accepted; anything else is refused and never stored. This is stricter than the older M0
   GDELT helper, which also strips `ref` and trailing slashes.
3. **Hashes are signals, not verdicts.** The payload hash identifies identical bytes; the normalized
   title hash (Unicode-folded, case-folded, whitespace collapsed, edge punctuation trimmed, inner
   words untouched) identifies the same headline. Neither merges anything by itself.
4. **Near-duplicate detection and clustering are NOT built.** When they are (SimHash/MinHash,
   entity overlap, a time gate), the rule is to prefer under-clustering: two company events in the
   same minute are not one event.

## Alternatives considered

* Merge by headline similarity across sources. Rejected: it counts one wire story as one source and
  hides which publishers actually reported it.
* Strip every parameter that looks like noise. Rejected: it can merge two different pages.

## Consequences

Some true duplicates stay separate items until clustering links them as one event. That is the
intended direction of error.

## Security/risk impact

URL canonicalization is also the gate that keeps hostile schemes out of storage and links.

## Migration/rollback

None. The unique constraints (`source_id + source_item_id`, and `source_id + canonical_url` where
there is no id) are in migration `a1c3e5f70012`.

## Revisit trigger

A site where a currently-kept parameter is pure tracking (add it to the list, with a test), or the
near-duplicate baseline.

## Verification sources

`spec/milestones/M09.md` M9.15, M9.16; `apps/api/tests/unit/news/test_news_domain.py`
(`TestUrls`, `TestIdentity`), `apps/api/tests/integration/test_news_ingest_postgres.py`.
