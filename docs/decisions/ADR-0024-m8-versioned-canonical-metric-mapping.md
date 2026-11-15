# ADR-0024 --- M8 versioned canonical metric mapping

Status: Accepted

Date: 2026-10-18

## Context

Companies tag the same thing with different XBRL concepts, and taxonomies add, deprecate and
restructure concepts every year. Normalization therefore has to be reproducible: the same raw facts
under the same mapping give the same canonical values, and a changed mapping must not silently
change history.

## Source requirements

`spec/milestones/M08.md` M8.23-M8.28 (dictionary, mapping, versions, custom tags, dimensions,
duplicates), M8.57 (statuses), M8.76-M8.79 (versions, reprocessing, review queue).

## Decision

1. **A small canonical dictionary, in code, versioned.** 20 metrics (`mappings.METRICS`), each with a
   unit family and a period type. The mapping rules, their priorities, validity dates and review
   status live in `mappings.py` under `MAPPING_VERSION` (`us-gaap-map-v1`, written against taxonomy
   `us-gaap-2026`). The spec's `canonical_metrics` / `canonical_metric_mappings` tables are NOT
   created: a database copy would be a second place to change a rule and a way for code and data to
   disagree. Revisit if mapping review by a person (M8.78) needs to edit rules without a release.
2. **Every normalized fact records `mapping_version` and `parser_version`**, and a
   `normalization_runs` row records both for each run (M8.76).
3. **Nothing is guessed.** An unmapped concept is `UNMAPPED`; a custom (issuer-defined) tag is
   `CUSTOM_TAG_REVIEW` and is never fuzzy-matched to a standard metric; a fact with dimensions
   (segments) is `DIMENSIONED_EXCLUDED`; a unit or period type that does not fit the metric is
   `UNIT_MISMATCH` / `PERIOD_MISMATCH`. Every exclusion is counted by status in the run summary.
4. **Duplicates are resolved by rule, ambiguity is a status.** Among facts for one metric and period
   the target filing then the rule priority decide; equal-value repeats are one fact; different
   values at the top rank are `AMBIGUOUS` and nothing is picked.
5. **Reprocessing adds rows, never rewrites.** A normalized fact's id includes the mapping version,
   so a new version inserts new rows beside the old ones (true of every kind, ambiguous markers and derived quarters included; pinned by a test). An issuer's CURRENT version is the one its
   newest run recorded; every read and every supersession pass is limited to it
   (`fundamentals/versions.py`). The old reading stays queryable for audit and a changed reading is
   never mistaken for a restatement.
6. **Sign convention and derived metrics** are decided in ADR-0020.

## Alternatives considered

* Mapping tables in the database from the start. Rejected for now (decision 1).
* Fuzzy or label-based matching of custom tags. Rejected: it produces plausible wrong numbers.
* Overwrite normalized rows on reprocessing. Rejected: history would change under finished research.

## Consequences

Changing a mapping is a code change with a version bump and a rerun; until the rerun, readers keep
the old reading. The review queue (M8.78) and mapping confidence (M8.79) are not built.

## Security/risk impact

None beyond data quality: the failure this prevents is a wrong figure that looks right.

## Migration/rollback

No data is migrated. To go back, run the normalizer under the earlier code: its run becomes the
newest, and readers follow it. See `docs/runbooks/normalization-reprocessing.md`.

## Revisit trigger

A taxonomy release that deprecates a mapped concept, a second regulator's dictionary (KAP), or a
need to edit rules without a release.

## Verification sources

`spec/milestones/M08.md` M8.23-M8.28, M8.57, M8.76-M8.79;
`apps/api/tests/unit/fundamentals/test_normalization_core.py`,
`test_normalization_engine.py`,
`apps/api/tests/integration/test_fundamentals_api_postgres.py`
(`test_readers_follow_the_newest_normalization_run_and_old_rows_stay_auditable`).
