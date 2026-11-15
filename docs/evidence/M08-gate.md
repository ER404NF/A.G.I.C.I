# M8 gate: acceptance thresholds, test inventory (M8.101-M8.107), build order, ADRs, runbooks, doctor

Source: `spec/milestones/M08.md` (M8.90 thresholds, M8.98 sequence, M8.99 ADRs, M8.100 runbooks, M8.101-M8.107
tests numbered 1-134, M8.108 performance targets, M8.109 dashboard fields, M8.111 doctor). Written by the
foundation closeout (`docs/prompts/foundation-closeout.md`, item 08-01) on 2026-11-03.

Legend: **PASS** = a named test was run and passed; **PASS\*** = run, with the caveat in the evidence
column; **OPEN** = not built or not verified, the closing step is named (08-xx or 08-B); **OWNER** = only
a person can do it. A row is never PASS because code "looks right".

Short names in the evidence column: `SF` = `apps/api/tests/unit/fundamentals/test_sec_foundation.py`, `NC` =
`.../test_normalization_core.py`, `NE` = `.../test_normalization_engine.py`, `DM` = `.../test_derived_metrics.py`,
`RC` = `.../test_reconciliation.py`, `DF` = `.../test_diff.py`, `EV` = `.../test_events.py`, `AR` =
`.../test_archive.py`, `RV` = `.../test_review.py`; `API` = `apps/api/tests/integration/test_fundamentals_api_postgres.py`,
`ING` = `.../test_fundamentals_ingest_postgres.py`, `NRM` = `.../test_fundamentals_normalize_postgres.py`, `BULK` =
`.../test_fundamentals_bulk_postgres.py` (all real PostgreSQL); `FA` = `apps/api/tests/unit/providers/sec/test_fair_access.py`,
`TM` = `.../test_ticker_map.py`; web: `FP` = `fundamentals-panel.test.tsx`, `CP` = `compare-panel.test.tsx`,
`FMT` = `format.test.ts` (under `apps/web/src/features/fundamentals/`), `E2E` = `apps/web/e2e/fundamentals.spec.ts`.

Environment: Windows 11, PostgreSQL 18. No regulator was contacted by any test (SEC is parked on the
contact-email question, OWNER-ACTIONS 1); every fixture is synthetic. Nothing is committed and CI has run
none of this.

| Part | Rows | PASS | PASS* | OPEN | OWNER | EXCLUDED |
|---|---|---|---|---|---|---|
| M8 rows (tests 1-134, thresholds, performance, dashboard, build order, ADRs, runbooks, doctor) | 263 | 124 | 25 | 114 | 0 | 0 |

**M8 is not closed.** The SEC side is built offline: raw store, submissions and company-facts parsing,
normalization with versioned mappings, period classification, derived quarters, TTM, reconciliation,
point-in-time reads (the leak guard is break-checked), filing diff, the event timeline and the
fundamentals panel. Missing, as the rows show: the whole KAP side (tests 61-85), XML hardening and
instance-document parsing, the `companyconcept` endpoint, statement tables and tabs, the document fetcher
and text store (four M10 tools wait for it), amendment lineage, the ticker-to-CIK import, every
performance measurement, the data-quality dashboard, the doctor, two ADRs and four runbooks.

## M8 rows (tests 1-134, thresholds, performance, dashboard, build order, ADRs, runbooks, doctor)

### M8.101 Core SEC tests (1-25)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | ticker -> CIK mapping | **PASS*** | TM (tests/unit/providers/sec/test_ticker_map.py) parses the SEC ticker file; importing it into issuers and validating against submissions is 08-10 |
| 2 | ten-digit CIK padding | **PASS** | SF 'test_cik_is_ten_digits_and_never_a_ticker_or_a_signed_number' |
| 3 | submissions recent filings | **PASS** | SF 'test_parses_filings_with_three_distinct_dates' |
| 4 | older submissions shard discovery | **PASS** | SF 'test_history_shards_are_listed_with_urls', 'test_a_history_shard_is_the_same_arrays_at_top_level' |
| 5 | accession idempotency | **PASS** | ING 'test_submissions_are_stored_raw_then_parsed_and_rerunning_changes_nothing'; SF 'test_accession_has_two_spellings_of_one_key' |
| 6 | archive URL generation | **PASS** | SF 'test_archive_urls_come_from_one_tested_helper', 'test_a_hostile_filename_never_becomes_a_url' |
| 7 | declared User-Agent | **PASS** | FA 'test_build_user_agent_matches_secs_documented_format', 'test_sec_http_client_sends_required_user_agent_header' |
| 8 | global rate limiter below project cap | **PASS** | FA 'test_sec_safe_rate_stays_below_the_published_10_per_second_limit', 'test_build_sec_rate_limiter_allows_a_burst_of_8' |
| 9 | retry on transient response | **PASS** | tests/unit/providers/test_provider_http_wiring.py (SEC cases, ADR-0066) |
| 10 | immutable artifact SHA-256 | **PASS** | SF 'test_bytes_are_stored_by_hash_and_read_back_verified', 'test_corruption_is_detected_on_read' |
| 11 | companyfacts parse | **PASS** | SF 'test_values_are_exact_decimals_never_floats'; tests/unit/providers/sec/test_companyfacts.py |
| 12 | companyconcept parse | **OPEN** | no model or client for the `companyconcept` endpoint exists: 08-02 |
| 13 | standard taxonomy fact | **PASS** | NC 'test_a_standard_concept_normalizes_with_its_rule_and_version' |
| 14 | custom concept retained raw | **PASS** | SF 'test_company_extensions_are_flagged_custom'; NC 'test_custom_tags_are_kept_raw_and_sent_to_review_never_fuzzy_matched' |
| 15 | custom concept not auto-mapped | **PASS** | NC same test; RV 'test_a_custom_tag_is_a_new_concept_to_review_never_matched_to_a_standard_one' |
| 16 | USD fact | **PASS*** | NC 'test_families', 'test_any_currency_is_an_acceptable_currency_family' (unit families; no test named for USD alone) |
| 17 | shares fact | **PASS** | NC 'test_dei_shares_outstanding_is_an_instant_shares_metric' |
| 18 | pure fact | **PASS*** | NC 'test_families' (pure is one of the families) |
| 19 | instant period | **PASS** | ING 'test_instant_and_duration_facts_are_stored_distinctly' |
| 20 | duration period | **PASS** | ING same test; NC 'test_durations_are_classified_from_their_own_dates' |
| 21 | decimals preserved / not scaled | **PASS*** | SF 'test_provenance_is_preserved_and_nothing_is_invented', 'test_values_are_exact_decimals_never_floats'; no test is named for the `decimals` field alone: 08-B |
| 22 | dimensions preserved | **PASS*** | company-facts JSON carries no dimensions; NC 'test_a_segment_fact_is_never_consolidated_revenue' covers the exclusion; preservation from an instance document needs the parser: 08-05 |
| 23 | dimensioned fact excluded from consolidated metric | **PASS** | NC 'test_a_segment_fact_is_never_consolidated_revenue'; RV 'test_segment_facts_are_not_review_items' |
| 24 | exact source filing linkage | **PASS** | API 'test_a_value_is_provenanced_to_its_filing_and_source_concept'; ING 'test_facts_that_arrive_before_their_filing_are_linked_afterwards' |
| 25 | amendment linkage | **OPEN** | amendments are flagged (NE 'test_amended_filings_are_flagged_and_capex_takes_the_canonical_sign') but `amendment_of` is never filled: 08-04 |

### M8.102 Period and normalization (26-45)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 26 | calendar-year Q1 | **PASS** | NC 'test_durations_are_classified_from_their_own_dates' |
| 27 | non-calendar fiscal Q1 | **PASS*** | NC 'test_instant_and_fiscal_label_cross_check' (labels cross-checked with dates); a fiscal-year-start-in-July case is not named: 08-B |
| 28 | 13-week quarter | **PASS** | NC 'test_days_are_inclusive', 'test_durations_are_classified_from_their_own_dates' |
| 29 | YTD H1 recognized as YTD | **PASS** | NC 'test_a_q2_filing_carries_three_and_six_month_facts_with_the_same_label'; NE 'test_the_same_label_carries_quarter_and_ytd_facts_apart' |
| 30 | Q2 derived from H1 - Q1 | **PASS** | NE 'test_q2_q3_q4_are_derived_by_subtraction_with_provenance' |
| 31 | Q3 derived from 9M - H1 | **PASS** | NE same test |
| 32 | derived input provenance | **PASS** | NE same test; API 'test_a_derived_quarter_is_its_own_labelled_series_with_both_inputs' |
| 33 | missing Q1 prevents Q2 derivation | **PASS** | NE 'test_a_missing_base_is_a_gap_not_a_guess' |
| 34 | incompatible units prevent subtraction | **PASS** | NE 'test_metrics_and_units_never_mix' |
| 35 | consolidation mismatch prevents derivation | **OPEN** | TTM refuses it (DM 'test_ttm_across_a_consolidation_scope_change_is_rejected') but the quarter derivation does not look at scope, because company-facts carries none: 08-05/08-07 |
| 36 | duplicate contexts deterministic | **PASS** | NC 'test_the_same_value_seen_twice_is_one_fact_and_deterministic'; NE 'test_ids_are_deterministic_so_a_rerun_creates_no_duplicates' |
| 37 | ambiguous duplicate flagged | **PASS** | NC 'test_different_values_at_the_same_rank_are_ambiguous_and_nothing_is_picked'; NE 'test_conflicting_values_in_one_filing_are_ambiguous_with_no_value' |
| 38 | zero preserved as zero | **OPEN** | no test names a reported zero: 08-B |
| 39 | missing not converted to zero | **PASS** | RC 'test_a_missing_operand_is_not_comparable_rather_than_failed'; FP 'shows a gap as a dash, not a zero' |
| 40 | mapping version persisted | **PASS** | NC 'test_a_standard_concept_normalizes_with_its_rule_and_version'; API 'test_readers_follow_the_newest_normalization_run_and_old_rows_stay_auditable' |
| 41 | taxonomy version persisted | **OPEN** | 08-B (the facts keep the taxonomy label; a persisted taxonomy VERSION is not asserted) |
| 42 | parser version persisted | **OPEN** | 08-B (`normalization_runs` records the mapping version; the parser version is not asserted) |
| 43 | custom-tag review queue | **PASS** | RV 'test_a_custom_tag_is_a_new_concept_to_review_never_matched_to_a_standard_one'; BULK 'test_review_lists_what_the_normalizer_could_not_decide_and_changes_nothing' |
| 44 | unit mismatch flag | **PASS** | RV 'test_a_mapped_concept_in_the_wrong_unit_is_a_unit_mismatch' |
| 45 | unusual-duration flag | **PASS** | NE 'test_an_unusual_duration_is_flagged'; NC 'test_an_odd_duration_is_unclassified_and_flagged_not_rounded' |

### M8.103 Restatement and point-in-time (46-60)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 46 | original 10-K visible before amendment | **PASS** | API 'test_a_read_as_of_before_the_restatement_cannot_see_it_in_any_form' (the read returns the original 100) |
| 47 | amendment invisible before its timestamp | **PASS** | API same test |
| 48 | amendment visible after the timestamp | **PASS** | API 'test_the_restatement_appears_exactly_when_it_became_knowable' |
| 49 | latest-known chooses the latest approved version | **PASS** | NC 'test_original_only_and_latest_known' |
| 50 | original-only returns the original | **PASS** | NC same test |
| 51 | later comparative restatement does not leak backward | **PASS** | NC 'test_as_filed_at_never_leaks_a_later_restatement_backwards'; NRM 'test_as_of_queries_never_leak_a_later_restatement_backwards' |
| 52 | knowledge_start correct | **PASS** | NC 'test_knowledge_start_is_the_later_of_regulator_and_our_observation' |
| 53 | knowledge_end set when superseded | **PASS*** | NC 'test_a_restatement_supersedes_from_its_own_knowledge_start_only'; NRM 'test_a_restatement_supersedes_only_from_its_own_knowledge_time' (the superseded version's end is asserted through the history) |
| 54 | first_observed preserved | **PASS** | ING 'test_a_corrected_filing_is_updated_but_first_observed_at_stays'; API 'test_syncing_again_changes_nothing_and_a_correction_never_moves_first_sight' |
| 55 | report period end never used as a knowledge timestamp | **PASS** | NE 'test_a_fact_whose_filing_time_is_unknown_is_never_normalized'; EV 'test_an_unknown_acceptance_time_is_not_replaced_by_the_filing_date' |
| 56 | as_of API anti-lookahead | **PASS** | API 'test_a_read_as_of_before_the_restatement_cannot_see_it_in_any_form' |
| 57 | TTM as-of excludes a future quarter | **PASS** | API 'test_ttm_as_of_before_a_restatement_never_uses_the_restated_quarter' |
| 58 | derived quarter inherits the latest input availability | **PASS** | NE 'test_a_derived_value_is_knowable_only_once_both_operands_were' |
| 59 | filing comparison at a historical as-of uses historical knowledge | **OPEN** | the diff route has no `as_of`: 08-B |
| 60 | reprocessing the parser does not alter original source timestamps | **PASS** | NRM 'test_rerunning_changes_nothing_and_is_audited'; API 'test_readers_follow_the_newest_normalization_run_and_old_rows_stay_auditable' |

### M8.104 KAP (61-85)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 61 | company/member identity fixture | **PASS*** | tests/integration/test_kap_import_postgres.py (M3 company list import, Turkish search); the M8 KAP adapter does not exist: 08-08 |
| 62 | disclosure ID parse | **OPEN** | 08-08 (the vendor OpenAPI copy in `tests/fixtures/data/mkk/` gives the contract) |
| 63 | publication timestamp parse | **OPEN** | 08-08 |
| 64 | Turkish text preserved | **OPEN** | 08-08 |
| 65 | English text preserved separately | **OPEN** | 08-08 |
| 66 | financial-report type | **OPEN** | 08-08 |
| 67 | material-event type | **OPEN** | 08-08 |
| 68 | consolidated scope | **OPEN** | 08-08 |
| 69 | unconsolidated scope | **OPEN** | 08-08 |
| 70 | 3-month period | **OPEN** | 08-08 |
| 71 | 6-month/YTD semantics | **OPEN** | 08-08 |
| 72 | 9-month/YTD semantics | **OPEN** | 08-08 |
| 73 | annual period | **OPEN** | 08-08 |
| 74 | presentation currency | **OPEN** | 08-08 |
| 75 | source scale | **OPEN** | 08-08 |
| 76 | zero attachments | **OPEN** | 08-08 |
| 77 | multiple attachments | **OPEN** | 08-08 |
| 78 | PDF hash | **OPEN** | 08-08 |
| 79 | source URL provenance | **OPEN** | 08-08 |
| 80 | delayed item-search data never overrides an exact report | **OPEN** | 08-08 |
| 81 | correction/restatement retained | **OPEN** | 08-08 |
| 82 | corporate-action mapping | **OPEN** | 08-08 |
| 83 | parser contract change fails loudly | **OPEN** | 08-08 (the MKK client already fails loudly on drift: tests/unit/providers/mkk; the M8 parser on top of it does not exist) |
| 84 | duplicate disclosure ingestion idempotent | **OPEN** | 08-08 |
| 85 | KAP/SEC event coexistence | **OPEN** | 08-08 (the `company_events` store is source-neutral by design: API 'test_every_filing_is_on_the_timeline_newest_first') |

### M8.105 Accounting and derived (86-100)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 86 | assets = liabilities + equity within tolerance | **PASS** | RC 'test_a_balanced_sheet_passes_with_a_zero_difference', 'test_rounding_inside_the_tolerance_still_passes' |
| 87 | reconciliation failure only flags | **PASS** | RC 'test_a_failure_only_flags_and_changes_nothing' |
| 88 | gross-profit derivation | **PASS** | DM 'test_gross_profit_is_revenue_minus_cost_of_revenue' |
| 89 | FCF derivation | **PASS** | DM 'test_free_cash_flow_adds_the_negative_capex_and_links_both_inputs' |
| 90 | current ratio denominator zero unavailable | **PASS** | DM 'test_current_ratio_with_a_non_positive_denominator_is_unavailable' |
| 91 | net margin denominator zero unavailable | **PASS** | DM 'test_net_margin_with_a_non_positive_revenue_is_unavailable' |
| 92 | YoY growth | **PASS** | DM 'test_revenue_growth_compares_the_same_period_one_year_apart' |
| 93 | negative prior denominator behavior defined | **PASS** | DM 'test_growth_off_a_zero_or_negative_base_is_unavailable'; ADR-0020 |
| 94 | TTM four compatible quarters | **PASS** | DM 'test_ttm_sums_four_compatible_quarters' |
| 95 | TTM missing quarter rejected | **PASS** | DM 'test_ttm_with_a_missing_quarter_is_rejected'; API 'test_a_missing_quarter_withholds_ttm_instead_of_summing_across_the_gap' |
| 96 | currency mismatch rejected | **PASS** | DM 'test_ttm_across_a_currency_change_is_rejected' |
| 97 | consolidation mismatch rejected | **PASS** | DM 'test_ttm_across_a_consolidation_scope_change_is_rejected' |
| 98 | fiscal-calendar transition flagged | **PASS** | DM 'test_ttm_across_an_unreconciled_fiscal_calendar_transition_is_withheld' |
| 99 | derived metric formula version | **PASS** | DM 'test_every_result_carries_the_formula_version_and_the_calculation_time' |
| 100 | all derived inputs linked | **PASS** | DM 'test_a_missing_input_is_unavailable_and_still_lists_the_inputs_it_had'; API 'test_ttm_is_the_sum_of_the_four_latest_quarters_with_full_provenance' |

### M8.106 Security (101-115)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 101 | XXE disabled | **OPEN** | no XML is parsed today (company-facts and submissions are JSON); the test is written with the instance-document parser: 08-05 |
| 102 | external DTD disabled | **OPEN** | 08-05 |
| 103 | XML entity expansion bounded | **OPEN** | 08-05 |
| 104 | ZIP bomb rejected | **PASS** | AR 'test_a_zip_bomb_is_refused_by_its_expansion_ratio' |
| 105 | oversized artifact rejected/configured | **PASS** | AR 'test_a_member_over_the_cap_is_refused_before_it_is_read', 'test_the_default_per_artifact_cap_is_the_specs_100_mb'; SF 'test_size_limit_and_naive_time_are_refused' |
| 106 | unsafe filename traversal neutralized | **PASS** | AR 'test_a_name_that_is_a_path_is_never_a_member'; SF 'test_a_forged_storage_path_cannot_escape_the_root' |
| 107 | filing script never executes in UI | **PASS*** | the UI renders no filing HTML at all today (FP 'never renders a hostile source URL as a link'); the statement and document views that would are 08-03 |
| 108 | HTML sanitized | **OPEN** | no filing HTML is rendered yet: 08-03 |
| 109 | SSRF host allowlist | **PASS*** | the fetch URLs come from one helper on fixed SEC hosts (SF 'test_archive_urls_come_from_one_tested_helper'); the registry allowlist is enforced by `ProviderHttp` base URLs (ADR-0066) |
| 110 | MIME mismatch flagged | **OPEN** | 08-03 (document fetch) |
| 111 | other-user private metadata IDOR denied | **PASS** | API 'test_unknown_things_are_404_and_the_routes_need_the_owner' |
| 112 | public filing content does not bypass app authorization | **PASS** | API same test |
| 113 | malformed decimal rejected | **PASS** | SF 'test_invalid_facts_are_refused_with_their_position' |
| 114 | NaN/Inf rejected | **PASS** | SF 'test_nan_and_infinity_literals_are_refused' |
| 115 | malformed date rejected | **PASS** | SF 'test_hostile_payloads', 'test_acceptance_time_needs_a_zone_and_is_normalised_to_utc' |

### M8.107 UI and provenance (116-134)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 116 | quarterly statement | **PASS*** | FP 'asks for the quarterly view and shows each value as a button into its provenance' (one table per metric group; the statement tabs `income/balance/cash flow` do not exist: 08-03) |
| 117 | annual statement | **PASS*** | FP 'switches to annual and to TTM, which says why a window is withheld'; statement tabs: 08-03 |
| 118 | TTM derived badge | **PASS** | FP 'says a value was derived here and how, never "reported"' |
| 119 | filing list filter | **PASS** | FP 'lists filings with three different times, filters, and pages'; E2E 'fundamentals: filings and events come from the same real filings' |
| 120 | filing detail source link | **PASS*** | FP 'never renders a hostile source URL as a link'; FMT 'lets only an https URL become a link'; a filing detail page does not exist: 08-03 |
| 121 | provenance popover | **PASS** | FP 'opens where a value came from, with the exact stored value, and gets the filing time lazily'; E2E 'fundamentals: values open their provenance, in every period view' |
| 122 | source concept visible | **PASS** | FP same test |
| 123 | amendment badge | **OPEN** | 08-B (verify and add the test; the list shows the form, not a named badge assertion) |
| 124 | quality flag visible | **OPEN** | 08-B |
| 125 | missing vs zero distinct | **PASS** | FP 'shows a gap as a dash, not a zero' |
| 126 | KAP language badge | **OPEN** | 08-08 |
| 127 | consolidated/unconsolidated badge | **OPEN** | 08-08 |
| 128 | compare current/previous | **PASS** | CP 'compares the newest filing with the previous one and shows the change and its percentage'; E2E 'fundamentals: two filings are compared ...' |
| 129 | signed percentage change | **PASS** | CP same test; DF 'test_a_percentage_prints_the_same_way_every_time_and_extremes_do_not_raise' |
| 130 | source-tag change warning | **PASS** | CP 'shows the context that a bare number change would lack'; DF 'test_a_changed_source_concept_is_flagged_and_warned_about' |
| 131 | event timeline order | **PASS** | FP 'lists the timeline with a source badge, and says when a time is only first sight'; API 'test_every_filing_is_on_the_timeline_newest_first' |
| 132 | keyboard-accessible tables | **PASS*** | FP 'returns focus to the value it opened from when it closes'; E2E 'fundamentals: no serious accessibility violations, light and dark' (axe); keyboard-only walk of the tables: 08-B |
| 133 | responsive filing table | **OPEN** | 08-B (no phone-width test of the filing list) |
| 134 | no uncited AI summary in M8 | **PASS*** | M8 renders no AI text; the M10 tools cite filings (tests/integration/test_assistant_fundamentals_tools_postgres.py 'test_each_filing_is_citable_with_its_document') |

### M8.90 Acceptance thresholds

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | SEC supported-form metadata ingestion success >= 99.5% on a fixture/regression corpus | **OPEN** | only synthetic fixtures exist; a real-filing corpus needs SEC access (OWNER-ACTIONS 1): 08-02 |
| 2 | raw artifact hash coverage = 100% | **OPEN** | verified-on-read is tested (SF 'test_corruption_is_detected_on_read'); the coverage figure is not computed anywhere: the M8 doctor, 08-B |
| 3 | normalized fact provenance coverage = 100% | **OPEN** | 08-B (doctor figure) |
| 4 | point-in-time leakage tests = 0 failures | **PASS** | rows 46-60: all PASS or OPEN-by-feature; the leak guard tests were break-checked (M08.md) |
| 5 | silent ambiguous mapping = 0 | **PASS** | NC 'test_different_values_at_the_same_rank_are_ambiguous_and_nothing_is_picked' |
| 6 | Decimal round-trip failures = 0 | **PASS*** | SF 'test_values_are_exact_decimals_never_floats'; API 'test_the_api_serves_exactly_what_the_database_holds' |
| 7 | IDOR failures = 0 | **PASS** | API 'test_unknown_things_are_404_and_the_routes_need_the_owner' |
| 8 | KAP parser contract fixture success = 100% before deploy | **OPEN** | 08-08 |

### M8.108 Performance targets

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | cached issuer fundamentals API p95 < 200 ms | **OPEN** | 08-B (benchmark on the real stack) |
| 2 | cached filing list p95 < 200 ms | **OPEN** | 08-B |
| 3 | statement table assembly < 100 ms for a typical issuer | **OPEN** | 08-B (assembly does not exist as a statement: 08-03) |
| 4 | point-in-time query < 300 ms for a typical issuer | **OPEN** | 08-B |
| 5 | 10 years of filing metadata load < 500 ms excluding remote fetch | **OPEN** | 08-B |
| 6 | normalization of an ordinary filing < 5 s CPU after the artifact is available | **OPEN** | 08-B |

### M8.109 Data-quality dashboard fields (per source/issuer)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | filings discovered | **OPEN** | `fundamentals status` reports counts for the mapping version only (BULK 'test_normalize_and_status_report_what_is_there'); the dashboard: 08-B |
| 2 | filings parsed | **OPEN** | 08-B |
| 3 | facts parsed | **OPEN** | 08-B |
| 4 | facts normalized | **OPEN** | 08-B |
| 5 | facts unmapped | **OPEN** | 08-B (the review command lists them: BULK 'test_review_lists_what_the_normalizer_could_not_decide_and_changes_nothing') |
| 6 | facts ambiguous | **OPEN** | 08-B |
| 7 | custom tags | **OPEN** | 08-B |
| 8 | reconciliation warnings | **OPEN** | 08-B |
| 9 | last successful ingestion | **OPEN** | 08-B |
| 10 | mapping version | **PASS** | BULK 'test_normalize_and_status_report_what_is_there' |
| 11 | parser version | **OPEN** | 08-B |

### M8.98 Implementation sequence (50 steps)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | freeze M8 terminology/ADRs | **PASS*** | eight of the ten ADRs exist (below) |
| 2 | issuer external-identity schema | **PASS** | M3 `issuer_identifiers` (SEC_CIK) reused; ING 'test_an_issuer_created_by_m3_enrichment_is_reused_not_duplicated' |
| 3 | raw-artifact store + SHA-256 | **PASS** | SF raw store tests |
| 4 | SEC rate-limited client and declared User-Agent | **PASS** | FA tests; ADR-0066 |
| 5 | import the official SEC ticker/CIK mapping | **PASS*** | TM parses it; import into issuers: 08-10 |
| 6 | SEC submissions ingestion | **PASS** | ING |
| 7 | filing metadata persistence/idempotency | **PASS** | ING |
| 8 | EDGAR archive URL/document fetcher | **PASS*** | URL helper yes; the document fetcher does not exist: 08-03 |
| 9 | SEC companyfacts ingestion | **PASS** | ING 'test_raw_facts_keep_exact_values_and_are_not_duplicated' |
| 10 | raw fact schema using Decimal | **PASS** | SF |
| 11 | taxonomy/unit/period preservation | **PASS** | SF 'test_period_type_and_dates_are_kept_exactly_as_filed' |
| 12 | canonical metric registry v1 | **PASS** | NC 'test_the_dictionary_is_the_spec_list_and_every_rule_points_into_it' |
| 13 | versioned mapping engine | **PASS** | NE 'test_every_kind_of_fact_gets_a_new_identity_under_a_new_mapping_version' |
| 14 | dimension filtering | **PASS** | NC segment test |
| 15 | duplicate/ambiguity handling | **PASS** | NC |
| 16 | quarter/YTD classification | **PASS** | NC |
| 17 | derived-quarter provenance | **PASS** | NE |
| 18 | amendments/restatement lineage | **PASS*** | restatement supersession yes; `amendment_of` never filled: 08-04 |
| 19 | point-in-time knowledge intervals | **PASS** | NRM |
| 20 | statement assembly | **OPEN** | the `financial_statements` and `statement_lines` tables do not exist: 08-03/08-04 |
| 21 | reconciliation diagnostics | **PASS** | RC |
| 22 | derived metrics + formula provenance | **PASS** | DM |
| 23 | SEC event creation | **PASS** | EV; API timeline tests |
| 24 | SEC bulk bootstrap path | **PASS*** | offline import from disk (BULK); the download/discovery side: 08-02 |
| 25 | KAP source contract fixtures | **OPEN** | 08-08 |
| 26 | KAP company identity adapter | **OPEN** | 08-08 |
| 27 | KAP disclosure discovery/fetch | **OPEN** | 08-08 |
| 28 | KAP attachments/raw artifacts | **OPEN** | 08-08 |
| 29 | KAP report metadata/consolidation/currency/period parsing | **OPEN** | 08-08 |
| 30 | KAP financial fact extraction | **OPEN** | 08-08 |
| 31 | KAP event taxonomy | **OPEN** | 08-08 |
| 32 | KAP delayed-item-search warning policy | **OPEN** | 08-08 |
| 33 | unified filing API | **PASS*** | SEC filings only |
| 34 | fundamentals/statement API | **PASS*** | fundamentals yes; `/statements/{type}` absent: 08-03 |
| 35 | `as_of` point-in-time API | **PASS** | API |
| 36 | filing numeric diff | **PASS** | DF; API diff tests |
| 37 | amendment diff | **PASS** | API 'test_an_amendment_is_compared_with_its_original_without_replacing_it' |
| 38 | document text/section extraction | **OPEN** | 08-03 |
| 39 | filing chunks for M10 | **OPEN** | 08-03 (four M10 tools wait for the filing-text store) |
| 40 | UI fundamentals tab | **PASS** | FP; E2E |
| 41 | filing list/detail | **PASS*** | list yes, detail page no: 08-03 |
| 42 | provenance popovers | **PASS** | FP |
| 43 | compare UI | **PASS** | CP |
| 44 | company event timeline | **PASS** | FP timeline test; API timeline tests |
| 45 | source health metrics | **OPEN** | 08-B |
| 46 | security parser suite | **PASS*** | ZIP/filename/size yes; XML hardening: 08-05 |
| 47 | anti-lookahead suite | **PASS** | rows 46-60 |
| 48 | source fixture regression | **OPEN** | 08-B |
| 49 | M8 doctor | **OPEN** | 08-B |
| 50 | close M8 only after the gates pass | **OPEN** | this file: M8 is not closed |

### M8.99 ADRs (ten named)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | m8-regulatory-source-of-truth | **PASS** | docs/decisions/ADR-0021-m8-regulatory-source-of-truth.md |
| 2 | m8-immutable-raw-artifacts | **PASS** | ADR-0022 |
| 3 | m8-decimal-financial-values | **PASS** | ADR-0023 |
| 4 | m8-versioned-canonical-metric-mapping | **PASS** | ADR-0024 |
| 5 | m8-point-in-time-fundamentals | **PASS** | ADR-0025 |
| 6 | m8-amendment-restatement-lineage | **OPEN** | 08-09 (written together with 08-04) |
| 7 | m8-quarter-vs-ytd-normalization | **PASS** | ADR-0026 |
| 8 | m8-accounting-sign-convention | **PASS** | ADR-0020 |
| 9 | m8-kap-public-source-adapter | **OPEN** | 08-09 (written with 08-08) |
| 10 | m8-unified-company-event-store | **PASS** | ADR-0027 |

### M8.100 Runbooks (ten named)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | sec-rate-limit-or-block | **PASS** | docs/runbooks/sec-rate-limit-or-block.md (written 2026-11-03 from `providers/sec/fair_access.py`) |
| 2 | sec-filing-parse-failure | **PASS** | docs/runbooks/sec-filing-parse-failure.md |
| 3 | xbrl-unmapped-concept | **PASS** | docs/runbooks/xbrl-unmapped-concept.md |
| 4 | xbrl-ambiguous-fact | **PASS** | docs/runbooks/xbrl-ambiguous-fact.md |
| 5 | normalization-reprocessing | **PASS** | docs/runbooks/normalization-reprocessing.md |
| 6 | point-in-time-leak-investigation | **PASS** | docs/runbooks/point-in-time-leak-investigation.md |
| 7 | kap-source-contract-break | **OPEN** | 08-09 |
| 8 | kap-financial-report-parse-failure | **OPEN** | 08-09 |
| 9 | filing-provenance-audit | **PASS** | docs/runbooks/filing-provenance-audit.md |
| 10 | adding-a-canonical-financial-metric | **PASS** | docs/runbooks/adding-a-canonical-financial-metric.md |

### M8.111 Doctor (34 lines; the command does not exist yet)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | issuer external IDs | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; ING issuer tests |
| 2 | raw artifact hashing/storage | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; SF raw store tests |
| 3 | SEC declared User-Agent | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; FA tests |
| 4 | SEC rate limiter | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; FA tests |
| 5 | SEC ticker/CIK import | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; no import yet (08-10) |
| 6 | SEC submissions ingestion | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; ING tests |
| 7 | SEC archive document fetch | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; no fetcher yet (08-03) |
| 8 | SEC companyfacts ingestion | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; ING tests |
| 9 | Decimal fact storage | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; SF tests |
| 10 | units/periods/dimensions | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; NC tests |
| 11 | canonical metric registry | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; NC tests |
| 12 | versioned mappings | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; NE tests |
| 13 | custom-tag preservation | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; NC, RV tests |
| 14 | ambiguity handling | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; NC tests |
| 15 | quarter/YTD normalization | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; NC, NE tests |
| 16 | amendment lineage | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; not built (08-04) |
| 17 | point-in-time knowledge model | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; NC, NRM tests |
| 18 | statement assembly | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; not built (08-03) |
| 19 | derived metric provenance | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; DM tests |
| 20 | SEC event store | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; EV tests |
| 21 | KAP source adapter | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; not built (08-08) |
| 22 | KAP disclosure ingestion | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; not built (08-08) |
| 23 | KAP financial report ingestion | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; not built (08-08) |
| 24 | KAP attachment preservation | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; not built (08-08) |
| 25 | KAP consolidation/currency/period semantics | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; not built (08-08) |
| 26 | unified company events | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; API timeline tests |
| 27 | filing comparison | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; DF tests |
| 28 | fundamentals API | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; API tests |
| 29 | as-of API | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; API tests |
| 30 | provenance UI | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; FP tests |
| 31 | parser security suite | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; AR tests; XML missing (08-05) |
| 32 | anti-lookahead suite | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; rows 46-60 |
| 33 | source fixture regression | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; no corpus (08-B) |
| 34 | KAP public source contract review (WARN/PASS) | **OPEN** | 08-B: `trading-platform fundamentals doctor` is not built; no KAP contract review exists (08-08) |

## Closing steps named above

| Step | What | Rows it closes |
|---|---|---|
| 08-02 | SEC `companyconcept` endpoint; online fetching with fair-access rules (mock-tested; the first real call is the owner's) | 12; threshold 1 |
| 08-03 | Document fetcher and text store, statement assembly and `/statements/{type}`, statement tabs, filing detail page, HTML sanitizing, MIME check | 107 (full), 108, 110, 116, 117, 120; steps 8, 20, 34, 38, 39, 41 |
| 08-04 | Tables for metrics, statements, lines, documents and relationships; `amendment_of` filled | 25; step 18, 20 |
| 08-05 | Instance-document (inline XBRL) parser with hardened XML; dimensions from the document; scope (consolidated) from the document | 22 (full), 35, 101-103; step 46 |
| 08-07 | Quarter derivation with each operand's own version, scope checked | 35 |
| 08-08 | KAP adapter built from the MKK OpenAPI document (fixtures, identity, disclosures, attachments, financial-report parsing, taxonomy, delayed-search policy, UI badges) | 61-85, 126, 127; threshold 8; steps 25-32 |
| 08-09 | ADRs for amendment lineage and the KAP adapter; runbooks for KAP contract break and KAP parse failure (the SEC rate-limit runbook was written 2026-11-03; the metric runbook already existed) | ADR 6, 9; runbooks 7, 8 |
| 08-10 | Ticker-to-CIK import validated against submissions | 1; step 5 |
| 08-B | Small tests and the doctor: reported zero, taxonomy and parser version persisted, as-of on the diff, amendment/quality badges, phone-width filing table, keyboard walk, performance benchmarks, dashboard fields, doctor command, fixture regression | 21, 27, 38, 41, 42, 59, 123, 124, 132, 133; thresholds 2, 3; M8.108; M8.109; doctor; steps 45, 48, 49 |
