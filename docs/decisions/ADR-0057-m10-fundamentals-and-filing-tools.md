# ADR-0057 --- M10 fundamentals and filing tools: `get_fundamentals`, `get_filing_list`

Status: Accepted (prototype; see ADR-0051)

Date: 2026-10-20

## Context

M10.12 lists `get_fundamentals`, `get_financial_statement`, `get_filing_list`, `get_filing_chunks`,
`compare_filings` and `search_internal_evidence` among the read-only tools. M10.26 makes point-in-time
mode mandatory for them: "filings available <= as_of" and "fundamentals knowledge interval includes
as_of". M10.19-M10.20 describe filing context and retrieval (structural filters first). M8 holds
the filings and the normalized, versioned financial facts (`fundamentals/queries.py`: `list_filings`,
`metric_points`, `ttm_windows`) and already answers "what was knowable at T" for facts.

## Source requirements

`spec/milestones/M10.md` M10.12, M10.19-M10.21, M10.26-M10.27, M10.29-M10.30;
`spec/milestones/M08.md` M8.37-M8.38 (derived values, TTM), M8.65-M8.68 (read side, point in time,
provenance).

## Decision

1. **Two tools over the M8 read side, no new queries about facts.**
   `get_fundamentals(instrument_id, period, periods?, metrics?)` returns, per metric, the newest
   `periods` (default 1, at most 8) values for `quarterly`, `annual` or `ttm`; `get_filing_list(
   instrument_id, form?, filed_from?, filed_to?, amendments?, limit?)` returns the company's filings
   newest first (default 20, at most 50) with the total that match and how many are left out. `period`
   is required: M8's "no period" view mixes in six- and nine-month cumulative durations, which a
   model would misread as quarters.
2. **A value is M8's value with its provenance.** Exact decimal text; unit; period start/end or
   as-of date; period semantics; origin (REPORTED by the company or DERIVED here, with its formula and
   flags); status; when it became knowable and, outside a replay, when a later filing replaced it;
   the accessions that confirmed it; and its filing (id, regulator, accession, form) and concept. A TTM
   window is `COMPUTED` or `UNAVAILABLE` with the reason (a withheld value says why instead of
   being absent), its formula and version, and its input fact ids. The currency is always the
   reported one; conversion is not built, and the tool does not offer it.
3. **Point in time is built in.** In a replay a fact is read as `AS_FILED_AT` the turn's `as_of`
   (M8.67): a restatement filed later cannot supply the value, end the earlier value's life or
   appear as a confirmation, and the status shown is derived from the history the read could see
   (never "superseded" for a replay that cannot know). A filing is listed only if it was knowable: the
   later of its acceptance and our first sight of it is not after `as_of` (`list_filings` gained an
   optional `as_of` using the same rule as `knowledge_start` and `list_events`; with no acceptance
   time it is known from first sight). TTM `calculated_at` is the decision time, never the clock.
4. **The instrument names the company.** The model supplies an `instrument_id` (the chart's; the
   instrument profile is unavailable in a replay, so an issuer id could not be learned there). The
   issuer is the one linked by `issuer_instrument_links` on the decision day (links carry validity
   dates; a replay uses the day of `as_of`). No linked company (`NO_ISSUER_LINKED`) or several
   (`SEVERAL_ISSUERS`) is reported with `found: false`; none is chosen.
5. **Outside text is fenced.** A regulator, accession, form, concept (a filer may invent one) or
   fiscal period is shown plainly only if it has the shape of a code; otherwise it is `null` and its
   cleaned, flagged text is under `untrusted`. A filing's free-text `items` and its document URL are
   always under `untrusted`. The per-value document URL is not repeated on every metric (the filing id
   and accession identify it; `get_filing_list` carries the URL).
6. **Bounded.** Fundamentals are capped at 60 000 bytes and the filing list at 40 000; over budget the
   oldest periods (or filings) are dropped uniformly and counted (`periods_omitted`,
   `filings_omitted`), and a result that cannot fit one period or one filing is refused, not
   emptied. Permissions: `fundamentals.read` and `filings.read` respectively.
7. **Not built, and why (a blocker, not a deferral).**
   * `get_financial_statement`: M8 has no statement entity and the canonical metrics carry no
     statement classification or line order; building a statement layout would invent a structure the
     frozen specification does not define.
   * `get_filing_chunks`, `compare_filings`, `search_internal_evidence` over filings: M8 stores filing
     metadata and normalized facts, not filing documents or sections ("no filing documents are stored
     yet", `api/routes/fundamentals.py`), so there is nothing to chunk, rank or compare. They become
     buildable when M8 stores prepared `FilingChunk`s (M10.19-M10.23).

## Alternatives considered

* Taking an `issuer_id` argument (as the API does). Rejected: a replay cannot call the profile tool
  that would reveal it, and an id the model must copy is one it can get wrong.
* Letting `period` default. Rejected, see 1.
* Returning every metric's whole history. Rejected: context minimization (M10.30); the newest few periods
  answer almost every question, and the model can ask for more.
* Building a statement view from the 20 canonical metrics. Rejected, see 7.

## Consequences

The assistant can quote a company's reported figures with the filing they came from and when they were
known, can say a trailing-twelve-month figure cannot be computed and why, and in a replay sees exactly
what a reader on that day could have seen. It cannot read or compare filing text, or show a
statement, until M8 stores the documents.

## Security/risk impact

Read only. The model supplies no time, company or currency. The instrument is checked before anything
is read. Text that came from filers is fenced; nothing in a result is an instruction.

## Migration/rollback

No schema change. `list_filings` gained an optional keyword (`as_of`); every existing caller is
unchanged.

## Revisit trigger

M8 stores filing documents and chunks (then `get_filing_chunks`, `compare_filings` and filing search
become buildable) or a statement entity; currency conversion is built; a company is linked to many
instruments of one kind (then "several issuers" may need a rule); live use shows the budgets are wrong.

## Verification sources

`spec/milestones/M10.md` M10.12, M10.19-M10.21, M10.26-M10.27;
`tests/integration/test_assistant_fundamentals_tools_postgres.py` (the M8 three-filing world: values,
provenance and fencing, periods and metrics, annual and TTM, replays before and after a restatement and
before any filing, link validity, no or several companies, permissions, schema refusals, the filing
list's filters, amendments and replay boundary cases, size to the byte, the `as_of` filing query).
