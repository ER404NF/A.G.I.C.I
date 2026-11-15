# ADR-0021 --- M8 regulatory source of truth

Status: Accepted

Date: 2026-10-18

## Context

Fundamentals reach this platform through several layers, each a view of the one before: the filing
document, the regulator's metadata about it, the regulator's extracted facts, bulk copies of those,
and our own normalized values. When two layers disagree, something has to be declared right, and the
declaration has to be in code and tests, not in someone's memory.

## Source requirements

`spec/milestones/M08.md` M8.1 (source-of-truth hierarchy), M8.2 (zero-budget acquisition), M8.59
(reconciliation), M8.88 (SEC Financial Statement Data Sets), M8.89 (validation layers).

## Decision

1. **The order, highest first, for U.S. issuers** (M8.1): the exact SEC filing / Inline XBRL
   document; SEC submission metadata; SEC XBRL facts (company facts); SEC bulk datasets used for
   backfill; and last, project-normalized fundamentals. A lower layer never overrides a higher one.
2. **Normalized values are views, never sources.** A normalized fact keeps the ids of the raw facts it
   was made from and the filing it came from. Nothing writes a "corrected" figure back over a filed
   one; a check that fails sets a flag and reports the difference (ADR-0020, `reconciliation.py`).
3. **What exists today is the third layer.** Company facts are the only source of numbers built so
   far. Inline XBRL document parsing (M8.15) is not built, so the first layer is held as the stored
   raw bytes of what was fetched (ADR-0022) rather than parsed from the filing itself. This ADR
   records that gap instead of hiding it: no value is described as "from the filing document".
4. **Bulk files and the online API are the same source.** `submissions.zip` and `companyfacts.zip`
   carry the same JSON the APIs serve and go through the same ingestion functions, so a bulk-imported
   issuer is stored exactly like a fetched one. The SEC Financial Statement Data Sets (M8.88) are for
   validating mappings and backfills only, never the sole source.
5. **Metadata and numbers have separate authority.** Filing identity, form, filing date, acceptance
   time and report period come from submissions metadata (the accession number is the key). A fact's
   own filing time comes from its filing's metadata, never from the fact's `filed` field, and a fact
   whose filing is unknown is not normalized (`unanchored`).
6. **The fiscal labels in a fact belong to its filing, not to the fact.** A comparative column in a
   10-K carries the 10-K's `fy`/`fp`; period meaning is derived from the fact's own dates (ADR-0026).

## Alternatives considered

* Treat company facts as ground truth and skip raw storage. Rejected: a parser bug could then only
  be fixed by contacting the regulator again, and nothing could be re-audited.
* Prefer our normalized value when it "looks cleaner" than the filed one. Rejected: that is a
  silent edit of public records; disagreements are surfaced, not resolved.

## Consequences

Anything shown as a company-reported number can be traced to a raw artifact and a filing. The
Inline XBRL layer and KAP (a different, weaker source set) remain open and will each need their own
position in this order when built.

## Security/risk impact

Public filings do not bypass authorization: every read of them is owner-only (M8.106 #112).

## Migration/rollback

None: this records the order the code already follows.

## Revisit trigger

Parsing Inline XBRL (it becomes the first layer in practice), adding a non-SEC regulator, or any
proposal to let a normalized value override a filed one.

## Verification sources

`spec/milestones/M08.md` M8.1, M8.2, M8.59, M8.88, M8.89;
`apps/api/tests/integration/test_fundamentals_normalize_postgres.py` (unanchored facts),
`apps/api/tests/unit/fundamentals/test_reconciliation.py` (a failure only flags).
