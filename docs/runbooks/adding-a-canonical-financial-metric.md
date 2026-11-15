# Runbook: adding a canonical financial metric

The dictionary and the mapping rules are code, versioned (ADR-0024). Adding a metric is a code change
with a version bump and a rerun, in this order.

## 1. Decide the metric

* A name in `snake_case`, a unit family (currency, per-share, shares, pure) and a period type
  (duration or instant). Currency durations (flows) are additive; per-share and share counts are
  never derived or summed (ADR-0026).
* Its sign: values are economic and signed (ADR-0020). A cash outflow is negative, so if filers tag
  the positive magnitude of a payment, the mapping rule carries `sign_multiplier = -1`.

## 2. Add it

In `apps/api/src/trading_platform/fundamentals/normalization/mappings.py`:

1. Add a `_m("<name>", unit_family, period_type, "<description>")` entry to `METRICS`.
2. Add one or more rows to the table in `_rules()`: `(taxonomy, concept, metric, priority, sign)`.
   A lower priority number wins when several concepts map to one metric; `sign` is `1`, or `-1` when
   filers tag the positive size of an outflow. Validity windows (`valid_from` / `valid_to`) exist on
   `MappingRule` and `rule_for(on=...)` honours them, but the table does not set them yet, so a
   concept that is only right for some years needs `_rules()` extended first.
3. Bump `MAPPING_VERSION` (for example `us-gaap-map-v2`) and, if the taxonomy release changed,
   `TAXONOMY_VERSION`.

## 3. Test it

* A rule test in `tests/unit/fundamentals/test_normalization_core.py` style: the concept maps, a
  wrong-unit fact is `UNIT_MISMATCH`, a dimensioned fact is `DIMENSIONED_EXCLUDED`.
* If it is a flow that can appear only as year-to-date, a derivation case.
* The point-in-time and API behaviour needs no new test: they are metric-agnostic.

## 4. Show it

In `apps/web/src/features/fundamentals/metric-info.ts` add its label and group. Until you do, the UI
still shows it, under "Other", with a humanized name.

## 5. Roll it out

```bash
cd apps/api && uv run pytest -q tests/unit/fundamentals tests/integration -k fundamentals
uv run trading-platform fundamentals normalize --all
uv run trading-platform fundamentals status
```

The new version's rows are added beside the old ones; readers switch to them when the run is
recorded, and the old reading stays for audit (`normalization-reprocessing.md`). Record the change in
`docs/evidence/M08.md` with the new mapping version.
