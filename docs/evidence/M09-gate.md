# M9 gate: required tests (M9.41), security, reliability, health, latency, build order, ADRs, runbooks, doctor

Source: `spec/milestones/M09.md` (M9.37 fetch reliability, M9.38 source health, M9.39 latency, M9.40 security,
M9.41 required tests (35 lines, unnumbered in the spec; numbered here in the spec's order), M9.42 order,
M9.43 ADRs, M9.44 runbooks, M9.45 doctor). Written by the foundation closeout
(`docs/prompts/foundation-closeout.md`, item 09-01) on 2026-11-03.

Legend: **PASS** = a named test was run and passed; **PASS\*** = run, with the caveat in the evidence
column; **OPEN** = not built or not verified, the closing step is named (09-xx or 09-B); **EXCLUDED** =
the spec's own words make it optional (cited); **OWNER** = only a person can do it. A row is never PASS
because code "looks right".

Short names in the evidence column (all under `apps/api/tests/`): unit, in `unit/news/`: `FE` =
`test_feeds.py`, `DO` = `test_news_domain.py`, `DI` = `test_discovery.py`, `UD` = `test_duplicates.py`, `UR` =
`test_entity_resolver.py`, `UR2` = `test_replay_order.py`, `CM` = `test_collector_metrics.py`, `RH` =
`test_registry_health_scheduler.py`; integration, in `integration/` and all on real PostgreSQL, prefix
`test_news_` unless stated: `IN` = `ingest_postgres`, `CO` = `collector_postgres`, `CR` = `corrections_postgres`,
`DU` = `duplicates_postgres`, `AP` = `api_postgres`, `EA` = `test_events_api_postgres`, `ER` =
`entity_resolution_postgres`, `ET` = `event_typing_postgres`, `EE` = `evidence_postgres`, `EX` =
`export_postgres`, `NF` = `filing_events_postgres`, `FI` = `filters_postgres`, `LA` = `latency_postgres`, `LC` =
`link_corrections_postgres`, `LE` = `live_events_postgres`, `LD` = `load_postgres`, `RP` = `replay_postgres`,
`SC` = `scheduler_postgres`, `DR` = `doctor_postgres`, `AN` = `test_assistant_news_tools_postgres.py`.

Environment: Windows 11, PostgreSQL 18. No SEC or BLS URL was requested by any test (parked on the
contact-email question, OWNER-ACTIONS 1); feed fixtures are saved or synthetic. Nothing is committed and CI
has run none of this.

| Part | Rows | PASS | PASS* | OPEN | OWNER | EXCLUDED |
|---|---|---|---|---|---|---|
| M9 rows (required tests, security, fetch reliability, health, latency, build order, ADRs, runbooks, doctor) | 174 | 124 | 34 | 15 | 0 | 1 |

**M9 is not closed.** The collector, the item and revision store, first-observed semantics, corrections,
entity links, the deduplication corpus, the point-in-time reads, replay, export, live delivery, the
calendar, macro releases, GDELT discovery, the AI evidence boundary and `news doctor` are built and tested.
Missing, as the rows show: the KAP adapter and its fixtures, a parse CPU-time limit (the SSRF guard and the
decoded-size limit were built 2026-11-03), reprocessing from the failure record and by parser version, the
full-size load run and the hours-long soak (the default test sizes are small), some health fields
(items per hour, duplicate ratio, the browser latency leg), the NER rung and event admin actions, the
sources of calendars, three ADRs and one runbook.

## M9 rows (required tests, security, fetch reliability, health, latency, build order, ADRs, runbooks, doctor)

### M9.41 Required tests (35, in the spec's order)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | SEC / Fed / ECB / BLS / KAP / GDELT valid fixtures | **PASS*** | SEC: NF 'test_each_filing_becomes_one_item_one_event_and_an_issuer_link_by_cik'; Fed/ECB feeds: FE 'test_an_rdf_feed_reads_the_central_bank_shape', 'test_an_rss_feed_becomes_items_with_the_publishers_own_strings'; GDELT: DI 'test_the_confirmed_shape_becomes_items_with_the_time_stated_in_utc'; BLS fixtures are in tests/unit/providers/bls (live parked, OWNER-ACTIONS 1); KAP has no fixture: 09-03 |
| 2 | empty feeds | **PASS** | FE 'test_an_empty_feed_is_valid_and_has_no_items'; DI 'test_no_articles_is_a_valid_empty_answer' |
| 3 | duplicates | **PASS** | IN 'test_the_same_sighting_twice_is_recorded_once', 'test_the_database_itself_refuses_a_duplicate_item' |
| 4 | malformed feeds | **PASS** | FE 'test_what_is_not_a_feed_is_refused_with_a_reason', 'test_one_bad_entry_does_not_cost_the_rest' |
| 5 | 429 / 5xx / timeouts | **PASS** | CO 'test_transient_failures_are_retried_with_backoff_then_succeed', 'test_rate_limiting_honours_retry_after_and_pauses_for_as_long_as_asked' |
| 6 | source layout change | **PASS*** | CO 'test_a_block_page_is_a_parse_failure_kept_as_a_hash_and_does_not_move_the_validators' (a block page; a changed-but-valid feed shape is not named) |
| 7 | DST / timezone parsing | **PASS*** | DO 'test_a_declared_source_zone_converts_a_bare_time_and_says_so', 'test_an_explicit_offset_beats_the_declared_zone'; no test names a DST transition day: 09-B |
| 8 | missing timezone | **PASS** | IN 'test_time_is_never_guessed'; DI 'test_an_unreadable_time_is_no_time_not_a_guess' |
| 9 | first_observed immutability | **PASS** | IN 'test_a_late_arriving_older_sighting_cannot_move_the_item'; NF 'test_a_correction_is_a_new_version_of_the_same_item_and_never_moves_first_sight' |
| 10 | corrections | **PASS** | CR 'test_a_plain_publisher_edit_is_an_update_never_a_correction', 'test_the_status_survives_the_publisher_editing_the_text_afterwards'; IN 'test_a_changed_title_adds_a_revision_and_the_original_claim_stays' |
| 11 | retractions | **PASS** | CR 'test_a_retraction_adds_a_version_and_keeps_the_original_claim'; AP 'test_a_retraction_is_visible_from_the_moment_it_was_recorded_and_not_before' |
| 12 | URL tracking normalization | **PASS** | DO 'test_only_known_tracking_parameters_are_removed' |
| 13 | syndicated duplicates | **PASS** | DU 'test_a_story_told_by_three_publishers_is_one_group_and_the_site_is_evidence' |
| 14 | false event merge regression | **PASS** | UD 'test_every_labelled_pair_is_judged_as_labelled', 'test_a_detector_that_merges_everything_is_caught_and_named_first' |
| 15 | explicit CIK / ticker / KAP linking | **PASS*** | CIK: NF 'test_each_filing_becomes_one_item_one_event_and_an_issuer_link_by_cik'; ticker: ER 'test_a_symbol_with_its_market_named_ties_the_instrument_and_a_bare_ticker_ties_nothing'; KAP: none, 09-03 |
| 16 | ambiguous ticker rejection | **PASS** | UR 'test_a_bare_ticker_is_never_a_company'; ER 'test_an_ambiguous_name_alone_ties_nothing_and_with_its_symbol_it_ties' |
| 17 | company rename / ticker change | **PASS** | ER 'test_a_name_applies_on_the_day_the_event_happened_not_the_day_it_is_read'; EA 'test_an_instrument_that_stopped_being_the_issuers_does_not_get_later_events' |
| 18 | multi-company article | **PASS*** | UD 'test_a_shared_company_among_several_is_enough' (the duplicate gate); an event tied to several companies in the API: 09-B |
| 19 | point-in-time feature assertion | **PASS** | EV 'test_a_guard_refuses_anything_available_after_the_decision_time' |
| 20 | revision leakage | **PASS** | AP 'test_a_point_in_time_read_serves_the_version_known_then_not_the_latest'; EA 'test_a_past_view_shows_the_version_of_the_item_that_existed_then' |
| 21 | replay ordering | **PASS** | RP 'test_the_stream_is_in_the_order_the_system_came_to_know_each_thing'; UR2 'test_time_comes_first_then_kind_then_id' |
| 22 | cursor stability during live inserts | **PASS** | AP 'test_cursor_paging_neither_repeats_nor_skips_even_when_the_feed_grows'; LD 'test_paging_a_large_feed_by_cursor_neither_repeats_nor_skips_while_new_items_arrive' |
| 23 | WebSocket reconnect / deduplication | **PASS** | web use-live-events.test.tsx 'does not take the first hello for a reconnection'; LE 'test_an_event_that_already_exists_is_not_announced_and_a_new_one_is_announced_once'; LE 'test_a_row_committed_late_with_an_older_timestamp_is_delivered_once_in_the_window' |
| 24 | chart marker stacking | **PASS** | apps/web chart-event-markers.test.ts 'stacks several events in one bar into one marker with a count, oldest first' |
| 25 | SSRF | **PASS** | tests/unit/data_sources/test_url_guard.py (37 tests): `PublicHostGuard` refuses loopback, private, link-local (the metadata address), shared, unspecified, multicast and reserved addresses, IPv6 equivalents and a name resolving to any of them; the directory fetcher applies it to the first request and every redirect hop (break-checked 7 of 8; the eighth, unwrapping an IPv4 address written in IPv6, is already done by Python 3.13 and kept as defense in depth) |
| 26 | private-IP redirects | **PASS** | CO 'test_a_redirect_to_another_host_is_refused_and_counted' and tests/unit/data_sources/test_url_guard.py 'test_a_redirect_hop_to_a_host_that_resolves_privately_is_refused_before_it_is_sent' (the second hop never leaves) |
| 27 | oversized payload | **PASS** | FE 'test_an_oversized_feed_is_refused_before_it_is_parsed'; DI 'test_an_answer_larger_than_a_feed_may_be_is_refused' |
| 28 | XXE | **PASS** | FE 'test_a_feed_that_declares_entities_is_refused' |
| 29 | script injection | **PASS** | EE 'test_hostile_headline_text_is_cleaned_flagged_and_only_ever_under_untrusted'; IN 'test_a_hostile_link_is_never_stored_but_the_item_still_is' |
| 30 | prompt injection | **PASS** | EE 'test_the_doctor_fails_a_cleaner_that_lets_hidden_text_through'; AN 'test_every_outside_string_is_under_untrusted'; DI 'test_a_headline_with_instructions_in_it_is_just_a_headline' |
| 31 | 10k-item batch | **PASS*** | LD 'test_a_large_batch_is_stored_once_per_item_and_polling_it_again_adds_nothing' runs 400 items by default and 10,000 with RUN_LOAD_TESTS=1: the full run is 09-08 |
| 32 | 100-event/min burst | **PASS*** | LD 'test_a_burst_of_events_reaches_every_socket_once_in_order_inside_the_target' runs 30 events in 6 s by default and 100 in 60 s with RUN_LOAD_TESTS=1: 09-08 |
| 33 | source outage isolation | **PASS** | SC 'test_one_failing_feed_does_not_stop_the_others_and_force_does_not_open_a_circuit'; CO 'test_the_circuit_belongs_to_one_feed_and_survives_a_restart' |
| 34 | DLQ recovery | **OPEN** | failures are recorded with the hash of the bytes (CO 'test_a_block_page_is_a_parse_failure_kept_as_a_hash...'), the runbook exists; nothing re-processes a recorded failure: 09-06 |
| 35 | parser-version reprocessing | **OPEN** | 09-06 |

### M9.40 Security (12)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | SSRF protection | **PASS** | tests/unit/data_sources/test_url_guard.py |
| 2 | private / loopback / link-local / metadata IP blocking | **PASS** | tests/unit/data_sources/test_url_guard.py (the parametrized address lists) |
| 3 | redirect revalidation | **PASS** | CO 'test_a_redirect_to_another_host_is_refused_and_counted'; every hop is checked for allowed host AND public address (tests/unit/data_sources/test_url_guard.py) |
| 4 | response-size limits | **PASS** | FE 'test_an_oversized_feed_is_refused_before_it_is_parsed' |
| 5 | decompression limits | **PASS** | tests/unit/data_sources/test_url_guard.py 'test_a_gzip_bomb_is_stopped_by_the_decoded_size_limit' (under 10 KB on the wire, 5 MB decoded, refused at the limit) |
| 6 | XML entity expansion disabled | **PASS** | FE 'test_a_feed_that_declares_entities_is_refused' |
| 7 | parse timeouts | **OPEN** | the fetch has connect/read timeouts; a CPU time limit on parsing a hostile feed does not exist: 09-B1 |
| 8 | HTML sanitization / plain-text extraction | **PASS** | FE 'test_escaped_markup_is_still_removed_and_text_that_only_looks_like_a_tag_is_kept', 'test_markup_that_was_escaped_twice_does_not_come_out_as_tags' |
| 9 | no publisher HTML rendered directly | **PASS** | chart-compliance.test.ts 'no source writes raw HTML' (the whole web source, including the news and events views) |
| 10 | no API keys in the browser | **PASS** | chart-compliance.test.ts 'only the declared public setting is read from the build environment'; no-web-storage.test.ts provider-call audit |
| 11 | admin authorization | **PASS** | AP 'test_the_routes_refuse_bad_input_and_need_the_owner'; EA 'test_the_routes_need_the_owner' |
| 12 | prompt-injection isolation | **PASS** | EE doctor tests; AN 'test_every_outside_string_is_under_untrusted' |

### M9.37 Fetch reliability

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | ETag / If-None-Match when supported | **PASS** | CO 'test_the_next_poll_asks_conditionally_and_a_304_is_a_cheap_success' |
| 2 | Last-Modified / If-Modified-Since when supported | **PASS*** | CO same test keeps both validators ('test_a_feed_is_read_recorded_and_its_validators_kept') |
| 3 | retry on timeout, 429, selected 5xx with backoff and jitter | **PASS** | CO 'test_transient_failures_are_retried_with_backoff_then_succeed'; ADR-0066 `ProviderHttp` schedule |
| 4 | no aggressive retry of 401, 403, permanent malformed request | **PASS** | CO 'test_a_refusal_is_not_retried_and_pauses_the_feed_for_hours' |
| 5 | per-source circuit breaker | **PASS** | CO 'test_repeated_failures_open_the_circuit_and_it_makes_no_requests_while_open', 'test_the_cooldown_grows_with_each_further_failure_up_to_a_cap' |
| 6 | per-source DLQ | **PASS*** | the run record is the dead-letter trail (models.py); re-processing from it: 09-06 |

### M9.38 Source health: states and metrics

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | HEALTHY | **PASS** | RH 'test_a_polled_feed_is_healthy_even_when_it_has_published_nothing_for_days', 'test_a_not_modified_answer_is_a_healthy_poll' |
| 2 | DEGRADED | **PASS** | RH 'test_each_kind_of_failure_has_its_own_state' |
| 3 | STALE | **PASS** | RH 'test_no_successful_poll_for_several_intervals_is_stale', 'test_the_stale_limit_scales_with_the_interval_and_has_a_floor' |
| 4 | RATE_LIMITED | **PASS** | RH 'test_each_kind_of_failure_has_its_own_state' |
| 5 | AUTH_ERROR | **PASS** | RH same test |
| 6 | PARSER_BROKEN | **PASS** | RH same test |
| 7 | DISABLED | **PASS** | RH 'test_a_switched_off_source_is_disabled_whatever_else_is_true'; SC 'test_a_disabled_source_reads_as_disabled' |
| 8 | last successful poll | **PASS** | AP 'test_source_health_is_read_from_what_the_collector_recorded' |
| 9 | last new item | **PASS*** | CM 'test_the_age_of_the_newest_item_is_the_freshness_of_the_feed' (the metric); the health route's own field: 09-10 |
| 10 | HTTP failures | **PASS** | CM 'test_a_failed_fetch_is_an_error_of_the_matching_type' |
| 11 | 429 count | **PASS*** | CM same group; a dedicated 429 counter on the health route: 09-10 |
| 12 | parser failures | **PASS** | CM 'test_a_feed_that_cannot_be_read_is_an_invalid_response' |
| 13 | items per hour | **OPEN** | 09-10 |
| 14 | duplicate ratio | **OPEN** | 09-10 (duplicates are counted per poll: CM 'test_a_good_poll_counts_the_request_the_success_the_new_items_and_the_duplicates'; the ratio is not computed) |
| 15 | p50 / p95 / p99 ingestion latency | **PASS*** | LA 'test_publish_to_first_seen_is_counted_per_source_and_a_publisher_clock_ahead_apart', 'test_observe_to_persist_is_measured_for_collected_items_and_is_small' (the route reports legs; whether p50/p95/p99 are all reported: 09-10) |
| 16 | a quiet weekend feed is not broken | **PASS** | RH 'test_a_polled_feed_is_healthy_even_when_it_has_published_nothing_for_days' |

### M9.39 Latency telemetry

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | source_publish -> first_observed | **PASS** | LA 'test_publish_to_first_seen_is_counted_per_source_and_a_publisher_clock_ahead_apart' |
| 2 | first_observed -> persisted | **PASS** | LA 'test_observe_to_persist_is_measured_for_collected_items_and_is_small' |
| 3 | persisted -> WebSocket | **PASS** | LA 'test_the_route_reports_the_delivery_leg_when_the_live_publisher_is_running'; LE 'test_the_delay_is_measured_only_when_someone_is_listening' |
| 4 | WebSocket -> UI render | **OPEN** | no browser measurement exists: 09-10 |
| 5 | observe -> persist p95 < 2 s | **PASS*** | LA 'test_a_slow_write_is_called_over_the_target' (the check); measured value on the real stack: 09-08 |
| 6 | persist -> WS p95 < 500 ms | **PASS*** | LD 'test_a_burst_of_events_reaches_every_socket_once_in_order_inside_the_target' |
| 7 | WS -> visible p95 < 500 ms | **OPEN** | 09-10 |

### M9.42 Implementation order (49 steps)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | freeze terminology: observation / news / event | **PASS** | ADR-0028 |
| 2 | source registry | **PASS** | RH 'test_the_shipped_config_is_valid_and_every_payload_policy_has_its_basis' |
| 3 | immutable raw observation store | **PASS** | IN 'test_the_bytes_are_kept_only_where_the_sources_rights_allow_it'; EX 'test_the_verifier_catches_a_changed_file'; doctor observation gate |
| 4 | news item + revision schema | **PASS** | IN revision tests |
| 5 | market event schema | **PASS** | ET typing tests; events API |
| 6 | source cursors / runs | **PASS** | CO run/validator tests |
| 7 | safe HTTP fetcher | **PASS*** | https only, allowlist, size and decoded-size limits, entities, redirect and private-address checks are tested; a parse CPU timeout is not: 09-B1 |
| 8 | retry / backoff / circuit breaker | **PASS** | CO |
| 9 | timestamp normalization | **PASS** | DO |
| 10 | URL normalization | **PASS** | DO |
| 11 | exact dedupe | **PASS** | IN 'test_the_database_itself_refuses_a_duplicate_item' |
| 12 | SEC adapters | **PASS*** | filing bridge (NF); the online SEC polling adapter: 09-02 |
| 13 | connect SEC events to M8 filing identities | **PASS** | NF 'test_each_filing_becomes_one_item_one_event_and_an_issuer_link_by_cik' |
| 14 | Fed adapter | **PASS** | feeds config + FE; CO |
| 15 | ECB adapter | **PASS** | same |
| 16 | BLS adapter | **PASS*** | offline-built (tests/unit/providers/bls); live parked, OWNER-ACTIONS 1 |
| 17 | isolated KAP public adapter | **OPEN** | 09-03 |
| 18 | freeze KAP contract fixtures | **OPEN** | 09-03 (08-08 shares the fixtures) |
| 19 | GDELT discovery | **PASS** | DI, DP tests; ADR-0048 |
| 20 | scheduler priorities | **PASS** | SC 'test_a_cycle_polls_official_sources_first_and_spaces_requests_to_one_host'; DI 'test_the_priorities_follow_the_spec' |
| 21 | integrate M8 canonical companies | **PASS** | NF, ER |
| 22 | alias / entity resolver | **PASS*** | ER, UR; the NER rung (M9.15-M9.16) and non-issuer entities: 09-04 |
| 23 | event taxonomy | **PASS** | tests/unit/news/test_taxonomy.py; ET |
| 24 | deterministic classification | **PASS*** | ET, tests/unit/news/test_classification.py; most real headlines stay untyped by design (coverage): 09-13 |
| 25 | near-duplicate baseline | **PASS** | UD, tests/unit/news/test_similarity.py |
| 26 | event clustering | **PASS*** | DU group tests, UD clusterer tests; merge/split/change-primary-source admin actions (M9.17): 09-05 |
| 27 | correction / retraction chains | **PASS*** | CR, LC; automatic correction/retraction signals: 09-17 |
| 28 | scheduled events | **PASS*** | tests/integration/test_news_scheduled_postgres.py; sources of calendars and a scheduler polling around entries: 09-11 |
| 29 | REST API | **PASS** | AP, EA |
| 30 | cursor pagination | **PASS** | AP 'test_cursor_paging_neither_repeats_nor_skips_even_when_the_feed_grows' |
| 31 | WebSocket live events | **PASS** | LE; web use-live-events.test.tsx |
| 32 | news UI | **PASS** | web news-feed.test.tsx; e2e news.spec.ts |
| 33 | filters / search | **PASS** | FI; web news-filters.test.tsx; SR tests/unit/news/test_search.py |
| 34 | chart event markers | **PASS** | chart-event-markers.test.ts; e2e events.spec.ts; ADR-0038 |
| 35 | provenance timeline | **PASS*** | item detail with every revision (AP 'test_detail_shows_the_item_with_every_revision_and_the_sources_policy'); the event details view and clickable marker popup: 09-12 |
| 36 | source-health dashboard | **PASS*** | route yes (AP health test); fields and UI: 09-10 |
| 37 | latency telemetry | **PASS*** | LA; browser leg: 09-10 |
| 38 | replay | **PASS** | RP |
| 39 | point-in-time export | **PASS** | EX |
| 40 | anti-lookahead assertions | **PASS** | EV, RP, EA |
| 41 | AI evidence API | **PASS*** | EE; ADR-0043; items depending on M10 (research mode, citation UI): 09-14 |
| 42 | prompt-injection boundary tests | **PASS** | EE doctor tests; AN |
| 43 | optional third-party enrichment after terms review | **EXCLUDED** | optional by the spec's own wording ('only after current terms review'); no enrichment is built and none is claimed |
| 44 | adapter regression | **PASS*** | feed fixtures per source; KAP missing |
| 45 | entity / dedupe regression | **PASS** | UD, ER |
| 46 | security suite | **PASS*** | see the M9.40 rows |
| 47 | load / soak suite | **PASS*** | LD at reduced size by default; the full and hours-long run: 09-08 |
| 48 | M9 doctor | **PASS*** | `news doctor` exists (tests/integration/test_news_doctor_postgres.py); the KAP and soak lines say so: 09-B |
| 49 | close M9 only after all required gates pass | **OPEN** | this file: M9 is not closed |

### M9.43 ADRs (ten named)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | m9-official-sources-first | **PASS** | docs/decisions/ADR-0079-m9-official-sources-first.md (written 2026-11-03) |
| 2 | m9-news-item-vs-market-event | **PASS** | ADR-0028 |
| 3 | m9-first-observed-time | **PASS** | ADR-0029 |
| 4 | m9-immutable-revisions | **PASS** | ADR-0030 |
| 5 | m9-gdelt-discovery-not-authority | **PASS** | ADR-0048 |
| 6 | m9-kap-adapter-isolation | **OPEN** | 09-07 (written with 09-03) |
| 7 | m9-deterministic-dedupe | **PASS** | ADR-0031 |
| 8 | m9-point-in-time-news | **PASS** | ADR-0029 (first-observed time and point-in-time news are one record), ADR-0035 |
| 9 | m9-copyright-minimal-storage | **PASS** | ADR-0032 |
| 10 | m9-untrusted-content-ai-boundary | **PASS** | ADR-0043 holds the decision and now says so in its header (it is the M9.43 ADR under the name its first task used) |

### M9.44 Runbooks (eleven named)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | news-source-outage | **PASS** | docs/runbooks/news-source-outage.md |
| 2 | news-parser-breakage | **PASS** | docs/runbooks/news-parser-breakage.md |
| 3 | news-rate-limit | **PASS** | docs/runbooks/news-rate-limit.md |
| 4 | news-duplicate-storm | **PASS** | docs/runbooks/news-duplicate-storm.md |
| 5 | event-false-merge | **PASS** | docs/runbooks/event-false-merge.md |
| 6 | event-entity-mislink | **PASS** | docs/runbooks/event-entity-mislink.md |
| 7 | news-correction-retraction | **PASS** | docs/runbooks/news-correction-retraction.md |
| 8 | news-dlq-recovery | **PASS** | docs/runbooks/news-dlq-recovery.md |
| 9 | kap-contract-change | **OPEN** | 09-07 |
| 10 | gdelt-degradation | **PASS** | docs/runbooks/gdelt-degradation.md |
| 11 | news-point-in-time-audit | **PASS** | docs/runbooks/news-point-in-time-audit.md |

### M9.45 Doctor (28 lines)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | source registry | **PASS** | `news doctor` registry gate: DR 'test_registry_drift_a_missing_config_and_a_missing_family_are_reported' |
| 2 | immutable observations | **PASS** | DR 'test_stored_bytes_that_changed_or_vanished_fail_the_observation_gate' |
| 3 | timestamp normalization | **PASS** | DR 'test_a_wrong_time_zone_handling_in_the_stored_data_fails_the_gate' |
| 4 | first-observed semantics | **PASS** | DR 'test_a_moved_first_sight_or_a_gap_in_the_history_fails_the_gates' |
| 5 | URL normalization | **PASS** | DR 'test_a_stored_url_that_is_not_canonical_fails_the_url_gate' |
| 6 | exact dedupe | **PASS** | DR 'test_two_items_of_one_source_at_one_address_are_a_warning_not_a_merge' |
| 7 | near-duplicate regression | **PASS** | DR 'test_a_detector_that_merges_different_stories_fails_the_duplicate_gates' |
| 8 | event clustering regression | **PASS** | DR same test |
| 9 | SEC adapter | **PASS*** | DR 'test_filings_that_were_never_bridged_are_a_warning_with_the_command'; the online adapter: 09-02 |
| 10 | Fed adapter | **PASS** | DR 'test_a_source_the_world_refuses_is_a_warning_in_health_and_the_adapter' |
| 11 | ECB adapter | **PASS** | DR same test |
| 12 | BLS adapter | **PASS*** | offline only; BLS is parked (OWNER-ACTIONS 1) |
| 13 | KAP public adapter contract (PASS/WARN) | **OPEN** | no KAP gate: 09-03 |
| 14 | GDELT discovery | **PASS** | DR 'test_the_discovery_gate_warns_with_no_query_and_passes_with_a_healthy_world' |
| 15 | entity resolution | **PASS** | tests/integration/test_news_entity_resolution_postgres.py 'test_the_doctor_passes_when_every_text_link_is_explained' |
| 16 | taxonomy | **PASS** | DR 'test_an_event_whose_type_cannot_be_traced_is_a_warning' |
| 17 | corrections / retractions | **PASS** | DR 'test_a_recorded_change_without_a_note_or_that_edited_the_text_fails' |
| 18 | REST API | **PASS*** | covered through the other gates; no gate calls the routes |
| 19 | WebSocket | **PASS** | DR 'test_the_websocket_gate_passes_on_fixtures_and_says_what_it_did_not_exercise' |
| 20 | news UI | **OPEN** | no gate; web tests and e2e exist: 09-B |
| 21 | chart markers | **OPEN** | no gate; chart-event-markers.test.ts exists: 09-B |
| 22 | source health | **PASS** | DR 'test_a_source_the_world_refuses_is_a_warning_in_health_and_the_adapter' |
| 23 | latency telemetry | **PASS** | tests/integration/test_news_latency_postgres.py 'test_the_doctor_says_what_is_measured_and_what_is_not' |
| 24 | replay | **PASS** | DR 'test_the_replay_gate_walks_the_stream_and_fails_when_it_is_out_of_order' |
| 25 | anti-lookahead | **PASS** | DR 'test_an_event_known_before_its_item_or_with_a_foreign_primary_item_fails' |
| 26 | SSRF / parser security | **PASS** | `news doctor` gates `parser security` and `fetch guard` (added 2026-11-03: private/loopback/link-local/metadata addresses, a private redirect hop, a gzip expansion past the limit, run through the real guard and fetcher with the network faked); DR 'test_a_gate_that_runs_the_code_fails_when_the_code_stops_keeping_its_rule' with the `fetch guard` case; the gate printed PASS from the real command |
| 27 | prompt-injection isolation | **PASS** | EE 'test_the_doctor_passes_the_isolation_check_on_a_hostile_fixture' |
| 28 | load / soak | **PASS*** | DR 'test_the_load_gate_fails_when_volume_is_handled_wrongly'; reduced size by default: 09-08 |

## Closing steps named above

| Step | What | Rows it closes |
|---|---|---|
| 09-B1 | A parse CPU-time limit for hostile feeds (the SSRF guard, the redirect re-checks, the decoded-size limit and the `fetch guard` doctor gate were built 2026-11-03) | M9.40 7 |
| 09-B | Small tests and doctor gates: a DST transition day, an event tied to several companies through the API, a news-UI gate and a chart-marker gate in `news doctor` | M9.41 7, 18; doctor 20, 21 |
| 09-02 | SEC online polling adapter (mock-tested; the first live poll is the owner's) | step 12; doctor SEC |
| 09-03 | KAP adapter built from the MKK OpenAPI document with frozen fixtures and its doctor line | M9.41 1, 15; steps 17, 18; doctor KAP |
| 09-04 | NER rung of entity recognition | step 22 |
| 09-05 | Event merge / split / change-primary-source admin actions | step 26 |
| 09-06 | Reprocessing from the failure record and by parser version | M9.41 34, 35; M9.37 6 |
| 09-07 | The KAP isolation ADR and the `kap-contract-change` runbook (official-sources-first and the AI-boundary cross-reference were done 2026-11-03) | ADR 6; runbook 9 |
| 09-08 | Full-size load run (`RUN_LOAD_TESTS=1`) and an hours-long soak, with durations and numbers recorded | M9.41 31, 32; M9.39 5; steps 47; doctor load |
| 09-10 | Health fields and the browser latency leg | M9.38 9, 11, 13-15; M9.39 4, 7; steps 36, 37 |
| 09-11 | Calendar sources and a scheduler polling around entries | step 28 |
| 09-12 | Event details view and clickable chart-marker popup | step 35 |
| 09-13 | Classifier coverage | step 24 |
| 09-14 | M10-dependent items: the exact interface M9 exposes | step 41 |
| 09-17 | Automatic correction and retraction signals | step 27 |
