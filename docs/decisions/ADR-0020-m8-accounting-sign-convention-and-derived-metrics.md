# ADR-0020 --- M8 accounting sign convention and derived-metric rules

Status: Accepted

Date: 2026-10-18

## Context

M8.60 says "M8 must create an ADR and tests before deriving ratios" and forbids silently mixing
sign conventions. The normalization engine (`fundamentals/normalization/`) already stores canonical
values with a project sign policy, but that policy only lived in a module docstring and the M8
evidence note "ADR still owed". Derived metrics (M8.37, M8.38) are the first code whose results
depend on that policy, so the decision has to be written down before they exist.

## Source requirements

`spec/milestones/M08.md` M8.37 (derived fundamentals), M8.38 (TTM), M8.60 (sign normalization),
M8.61 (recommended convention), M8.64 (missing values), M8.105 (tests 86-100).

## Decision

1. **Canonical values are economic and signed** (M8.61). Revenue and profit are positive when they
   are gains; a cash OUTFLOW is negative. Capital expenditure is therefore stored NEGATIVE; a
   filing that reports it as a positive magnitude of payments is mapped with `sign_multiplier=-1`.
   The filed value is never altered; the canonical value is a separate row. Source display sign is
   a UI concern and is kept separately.
2. **Formulas are written against that convention and nothing else**:
   `free_cash_flow = operating_cash_flow + capital_expenditures` (adding a negative number),
   `gross_profit = revenue - cost_of_revenue` (cost of revenue is a positive magnitude, as filed);
   results with a reported counterpart in the metric dictionary are stored under the dictionary's
   `_derived` name (`free_cash_flow_derived`, `gross_profit_derived`) so they cannot be mistaken
   for filed values,
   `current_ratio = current_assets / current_liabilities`, `net_margin = net_income / revenue`,
   `growth_yoy = (current - prior) / prior`.
3. **A derived value is never a number without provenance** (M8.37): it carries `formula`,
   `formula_version`, `input_fact_ids`, `calculated_at`, and the time it became knowable
   (`knowledge_start` = the latest of its inputs', so a point-in-time read never sees a derived
   value before all of its inputs were known). Derived values are labelled derived and are never
   presented as reported by the company.
4. **Unavailable is a status, never a zero or a guess** (M8.64). A zero denominator, a missing
   input, mismatched periods/units/consolidation scope, or a non-additive metric yields an explicit
   `UNAVAILABLE` result with a machine-readable reason.
5. **Explicit definitions where the spec asks for one**:
   * a ratio/margin whose denominator is zero or negative is unavailable (a negative revenue or
     negative current liabilities is a data problem, not a ratio);
   * year-over-year growth whose PRIOR value is zero or negative is unavailable
     (`NON_POSITIVE_BASE`): `(current - prior) / prior` flips meaning against a negative base, so no
     number is shown rather than a misleading one;
   * growth compares the same period kind exactly one year apart (350-380 days between period ends,
     which covers calendar and 52/53-week fiscal years).
6. **TTM = Q0 + Q-1 + Q-2 + Q-3** over four quarter-only facts of one currency flow metric. It is
   unavailable unless the four are contiguous, in one currency, in one consolidation scope, and
   together span about a year (357-378 days). A span outside that range is a fiscal-calendar
   transition that has not been reconciled: the result is `UNAVAILABLE` with reason
   `FISCAL_CALENDAR_TRANSITION` (that is how "flag" is realised - the value is withheld, the reason
   is recorded). Per-share and share-count metrics are never summed into a TTM (weighted share
   counts change between quarters), the same rule the quarter derivation already follows.
   A quarter that was itself derived (Q2 = H1 - Q1) may be an input and is flagged
   `INCLUDES_DERIVED_QUARTER`.

## Alternatives considered

* Store capex as a positive magnitude and subtract it. Rejected: it makes the canonical table
  disagree with cash-flow arithmetic (an outflow shown as a positive number) and needs a special
  case in every formula; the spec itself recommends economic signed values.
* Compute growth against `abs(prior)` for a negative base. Rejected: it produces a number that
  reads as "improved" or "worsened" depending on an unstated convention.
* Compute a TTM across a fiscal-calendar transition and only flag it. Rejected: a value summed
  over a stub period is not a trailing twelve months, and a flag is easy to lose downstream.

## Consequences

Every ratio consumer can rely on one sign convention. Some values the market shows (growth off a
loss-making base, a TTM across a fiscal-year change) are deliberately absent here until a reconciled
source exists. The derived-metric module is pure; persistence of derived rows (a table with the
same provenance fields) is a later step and does not change these rules.

## Security/risk impact

None beyond data quality: the failure mode this ADR prevents is a plausible-looking but wrong
financial number, so every refusal is explicit.

## Migration/rollback

No data is migrated. `FORMULA_VERSION` changes whenever a formula or one of the definitions above
changes, so rows computed under an old version stay identifiable.

## Revisit trigger

Adding a data source whose statements are scoped differently (KAP consolidated vs. solo), or any
request for growth/ratio values off a negative base, or a metric whose natural sign differs from the
convention above.

## Verification sources

`spec/milestones/M08.md` M8.37, M8.38, M8.60, M8.61, M8.64, M8.105;
`apps/api/tests/unit/fundamentals/test_derived_metrics.py`.
