# M6 acceptance inventory (M6.347) - status by section

Source: `spec/milestones/M06.md` M6.347 (300 test intentions). Legend: **PASS** = verified by a run here;
**PASS\*** = verified with the stated caveat; **OPEN** = not built or not verifiable here. Environment:
Windows 11, PostgreSQL 18, pure-Python float64 kernels. Nothing is committed and CI has run none of this.

**M6 is NOT closed.** The calculation engine, registry, execution service, API, layouts and the frontend
indicator logic exist and are tested. What is missing is everything that needs an external reference
(TA-Lib, TradingView), a checkpoint store, live delivery over the WebSocket, and the chart library.

**Hard limits of this environment, which decide many OPEN rows:**

* **(Superseded 2026-11-03, see "TA-Lib parity" below: NumPy 2.5.4 and TA-Lib 0.8.3 are now installed in a development-only group and the parity items are run.)** Originally: NumPy and TA-Lib were not installed and the loop did not download packages. Every "parity" item
  (74, 75, 91, 107, 122, 138, 156, 180, 190) is OPEN: the tests use hand-derived vectors and independently
  written reference implementations, which are useful but are NOT the external oracles the spec names.
* **No checkpoints exist** (M6.74-M6.76). Recursive indicators recompute from the start of the retained
  history on every change. Correct (batch = live is tested for every algorithm) but O(history).
* **No indicator WebSocket** exists, so the live section is only proven at the engine level.

## Sections

| Section (items) | PASS | PASS\* | OPEN | Notes |
|---|---|---|---|---|
| Registry / versioning (1-12) | 12 | 0 | 0 | unique ids and outputs, versions, defaults validate (every algorithm runs with defaults), renderer metadata complete (import-time guard), deterministic canonical spec JSON, same spec = same hash, parameter change = new hash, style change = same hash, engine version and `registry_build_id` (checksum of the public contract) emitted |
| Source conversion (13-25) | 13 | 0 | 0 | all seven sources, non-finite input rejected (engine guard added), timestamps strictly increasing and duplicates rejected (`bars.py`), Decimal -> float64 boundary documented; item 21 (negative / invalid volume) is PASS since 2026-11-06: the canonical M4 bar refuses a negative volume (`InvalidBarError`), `require_volume` refuses it for VWAP, OBV and VWMA on the batch and the checkpointed path, and the engine refuses NaN / infinite volume (`tests/unit/indicators/test_volume_policy.py`, 14 tests) |
| SMA (26-33) | 8 | 0 | 0 | hand vector, constant, length 1, first index, brute-force reference, batch = live, bounded recompute, gap taint clears |
| EMA (34-43) | 8 | 1 | 1 | item 41 checkpoint restore OPEN; 42 (gap taint persists) is PASS\*: shown on the recursive convergence horizon through RSI/ATR windows |
| WMA (44-50) | 7 | 0 | 0 | |
| RMA (51-57) | 6 | 0 | 1 | checkpoint restore OPEN |
| RSI (58-75) | 14 | 1 | 3 | 71 checkpoint, 74 TA-Lib parity, 75 TradingView vector OPEN; 65 (alternating) PASS\* through random-walk cases |
| MACD (76-91) | 13 | 1 | 2 | 89 checkpoint, 91 parity OPEN |
| Bollinger (92-107) | 14 | 1 | 1 | 107 parity OPEN; 104 compares against `math.fsum`, not NumPy (not installed) |
| TR / ATR (108-122) | 13 | 1 | 1 | 122 parity OPEN |
| Stochastic (123-138) | 14 | 1 | 1 | 134: brute-force rolling extrema, no deque (PASS\*); 138 parity OPEN |
| VWAP (139-156) | 12 | 3 | 3 | 143-145 weekly / monthly / custom-timestamp anchors OPEN (only session-id anchors are computed; equity session anchors need M4 calendar data); 155 checkpoint, 156 reference OPEN **UPDATED 2026-11-06: 142-145, 150, 151, 154, 155 and 248 are PASS (section "VWAP anchors"); 156 (reference comparison) stays with CLOSEOUT 06-07; the counts of this row are re-tallied when Step C ends.** |
| DMI / ADX (157-180) | 20 | 2 | 2 | equals Wilder's sum-form reference; 178 checkpoint, 180 parity OPEN |
| ROC (181-190) | 9 | 0 | 1 | 190 parity OPEN |
| OBV (191-201) | 9 | 1 | 1 | 199 checkpoint OPEN; the Pine/TA-Lib difference is documented and both seeds exist |
| API / service (202-215) | 13 | 2 | 0 | registry, calculate one/many (one M4 read serves several instances), 422 with per-field details, short history = warm-up not 500, hidden pre-roll, quality and build id, max points/instances |
| Live (216-228) | 12 | 1 | 0 | all on the one authenticated market-data socket; see "Live indicators (CLOSEOUT 06-03)" below; 225 is PASS\* (the application's M4 probe has no PostgreSQL integration test) |
| Layout / UI logic (229-240) | 12 | 0 | 0 | empty default, add, duplicates (EMA 20/50), remove, hide/show, reorder, style-only no recalc, parameter change new spec, stale response ignored, 409, IDOR |
| Rendering / UI (241-265) | 12 | 6 | 7 | **updated 2026-09-25 — the chart, indicator picker, settings dialog and style controls now exist and are tested/screenshotted; see below** |
| Accessibility (266-276) | 9 | 1 | 1 | **updated 2026-09-25 — the indicator UI now exists; item 276 fixed same day; see below** |
| Performance / reliability (277-288) | 3 | 0 | 9 | see below; checkpoints, cache, restart, outage and memory items OPEN |
| Security (289-300) | 8 | 0 | 4 | no eval / dynamic import / filesystem input / user code (static registry), invalid JSON and NaN/Inf rejected, absurd lengths bounded (max 5000), no credentials in responses; layout rendering as HTML, analytics leak, provenance and the M6 doctor are OPEN or unverified |

The per-section counts are my tally of the 300 intentions, not machine-checked; where a row mixes several
items the note names the exceptions.

## Rendering / UI and Accessibility, item by item (M6.347 246-276)

The chart, indicator picker, settings dialog, visibility toggle, pane reorder and style controls
were all built and verified (unit tests, component tests and live Playwright + screenshot checks
against real Coinbase-backfilled BTC-USD data) across this and earlier sessions. This is a careful
re-classification, not a bare "now it all works" — each PASS below cites what actually verified it,
and anything I don't have direct evidence for stays OPEN rather than being assumed.

Items 241-245 and 274 were OPEN here until 2026-11-06; they are PASS now, with evidence in the section "Textual summary and stale data (CLOSEOUT 06-06)" below (testing 244 and 245 found and fixed a real defect).

| # | Item | Status | Evidence |
|---|---|---|---|
| 246 | EMA overlay pane 0 | PASS | `chart-indicators.test.ts` (PRICE_OVERLAY -> pane 0), live screenshot |
| 247 | BB three overlay lines | PASS (2026-10-18) | live in the real chart on Coinbase-backfilled BTC-USD: upper, basis and lower all draw on the price pane (screenshot checked), the legend shows all three values, and `instruments.spec.ts` asserts the three lines get three DIFFERENT colours via the legend swatches. Found by that live pass: every output of an instance shared one colour, so upper/basis/lower (and Stochastic K/D, DMI) could only be told apart by label, against M6.251 "multiple lines need distinguishable colors"; each output now takes the next palette slot (`colorSlot = instance slot + output index`), histograms stay sign-coloured, and a custom `style.color` still overrides all of an instance's lines |
| 248 | VWAP overlay | PASS (2026-11-06) | was OPEN (anchors unavailable for every market); now see "VWAP anchors (CLOSEOUT 06-04)" |
| 249 | RSI own pane | PASS | tested + live screenshot (separate pane, oscillator) |
| 250 | RSI 30/70 lines | PASS | `reference_lines: [30, 70]` -> `createPriceLine` calls, tested in `lwc-controller.test.ts` |
| 251 | MACD lines + histogram | PASS | `chart-indicators.test.ts` ("a multi-output indicator gets a histogram and a line") |
| 252 | MACD zero line | PASS\* | same generic `referenceLines`/`createPriceLine` mechanism as RSI 30/70, but no fixture specifically sends MACD a zero reference line to assert on |
| 253 | Stoch K/D + 20/80 | PASS\* (2026-10-18) | live: K and D draw in their own bounded 0-100 pane in two colours, legend `k 26.28 d 26.09` (screenshot checked); the 20/80 reference lines are the same `createPriceLine` mechanism as RSI 30/70 and were visible in the screenshot, but no test asserts them for Stochastic specifically |
| 254 | ATR pane | PASS\* (2026-10-18) | added through the real UI: calculation 200, own pane, real value in the legend (`ATR (14) 2,091.98`), no console errors; not individually screenshotted or asserted |
| 255 | DMI three lines | PASS (2026-10-18) | live (screenshot checked): ADX, +DI and -DI draw as three lines in their own pane in three different colours, legend `adx 22.58 plus_di 18.27 minus_di 20.50` |
| 256 | ROC zero line | PASS\* (2026-10-18) | added through the real UI: calculation 200, own pane, real value in the legend (`ROC (9) -0.7551`), no console errors; the zero reference line is the same generic mechanism as RSI 30/70, not individually screenshotted or asserted |
| 257 | OBV pane | PASS\* | OBV renders (chip, no-settings-button case tested); its own pane assignment specifically isn't asserted, only the generic SEPARATE-policy mechanism it shares with RSI |
| 258 | bounded oscillator scale | PASS | `fixedRangeFor` + `autoscaleInfoProvider`, tested |
| 259 | warm-up no zero points | PASS | "warm-up draws nothing as zero" test |
| 260 | undefined point break | PASS (2026-10-18) | two levels: `indicator-plots` turns an undefined value after the first one into a whitespace point (`indicators.test.ts`), and `lwc-controller.test.ts` now asserts that point reaches the chart library as a bare `{ time }` with no `value` key (not 0, not null), so the line breaks instead of bridging or dropping to zero |
| 261 | crosshair legend | PASS (2026-10-18) | `IndicatorLegend` above the chart: one line per indicator instance (colour swatch, label, one value per output) that follows the chart's ONE shared crosshair (`LwcChartController.subscribeCrosshair`, M6.181/M6.271: no second crosshair system, one pointer-listener pair on the chart element, none per line). Pure value lookup in `indicator-legend.ts` (binary search, 10 tests incl. brute-force agreement); component tests in `price-chart.test.tsx`; live: `instruments.spec.ts` hovers real BTC-USD bars and sees real, different EMA values, then the latest again on leaving. A bar the indicator has no value for (warm-up, undefined point) shows `—`, never a zero (M6.182) |
| 262 | latest legend fallback | PASS (2026-10-18) | with no pointer on the chart the legend shows each output's newest defined value (M6.179). Live-checked against the SERVER's own last calculated point (`instruments.spec.ts` compares the legend with the newest EMA the API returned). Found live and fixed: the chart library also moves its own crosshair when data loads, with a real-looking time nobody pointed at, so the legend first showed an OLD bar's values (EMA 64,005 instead of 82,191) until the first hover. The controller now forwards a time only while the pointer is actually over the chart; checked to fail first at both the unit and the e2e level by reintroducing the bug |
| 263 | pane removal no horizontal jump | PASS\* (2026-10-18) | `lwc-controller.test.ts` adds two indicators (one on a new pane), recalculates, drops the pane and removes the last, asserting the controller never calls `fitContent`, never sets a visible range and never scrolls to the newest bar. Checked to fail by adding a `fitContent()` call. PASS\* because that is a test of the controller's calls against a fake chart; the real chart's visible range was not measured before and after a removal |
| 264 | adding indicator no viewport fit | PASS (2026-10-18) | pinned by the same controller test as 263 (add / recalculate / remove never fit, never set a range, never scroll), checked to fail when `fitContent()` is added |
| 265 | history prepend no viewport jump | PASS (2026-11-06) | the bars: `chart-session.test.ts` "prepends 1000 older bars once and restores the same visible range" (M05-gate 29, 65). The indicators that follow a prepend: `lwc-controller.test.ts` "adding, recalculating and removing indicators never moves the viewport" (no fit, no visible range set, no scroll, no time-scale reset) and `price-chart.test.tsx` "a longer calculation arriving after older bars were loaded never moves the viewport (M6.265)" (the longer answer updates the same line; no new visible range, no reset). Break-checked: a reset added to the chart's indicator effect and to `setIndicators` are both caught |
| 266 | indicator picker keyboard accessible | PASS (2026-10-18; fixed same day) | walked with the keyboard alone in real Chromium, which found two real bugs that native-controls-only had hidden: choosing a result with Enter closed the picker and dropped focus to `<body>`, and Escape did not close it. Now: opening puts focus in the search box, Escape closes and returns focus to the Indicators button, choosing a result returns it there too, and closing clears the search text. 5 component tests with real keyboard events (each checked to fail by removing its behaviour) plus a keyboard-only step in the shared `instruments.spec.ts` indicator test (checked to fail by removing the focus return) |
| 267 | search accessible | PASS | the search input is wrapped in a `<label>` ("Search indicators") |
| 268 | settings labels | PASS | every field (Length, Line colour, Line width, and per-parameter fields) resolves via `getByLabelText`/`getByRole(..., {name})` in tests |
| 269 | validation announced | PASS | invalid input shows `role="alert"` text, tested |
| 270 | pane controls labeled | PASS | hide/show, settings, move up/down and remove all carry `aria-label`s naming the indicator, tested |
| 271 | remove accessible | PASS | tested |
| 272 | hide accessible | PASS | tested (M6.172 tick) |
| 273 | move up/down accessible | PASS | tested, including the disabled state at each end of the list |
| 274 | crosshair indicator values in chart summary | PASS (2026-11-06) | was OPEN; see "Textual summary and stale data (CLOSEOUT 06-06)" |
| 275 | no live announcement flood | PASS\* (2026-10-18) | the only text that changes on every pointer move, the legend, is verified NOT to be a live region (unit test + live check that it carries no `aria-live`, and that the crosshair listener is attached once however often the chart re-renders). PASS\* because live indicator updates over a socket (216-228) do not exist yet, so nothing else could announce |
| 276 | no keyboard trap | PASS (fixed 2026-09-25) | Was a hand-rolled `<div role="dialog">`; rebuilt on the same `radix-ui` `Dialog` primitive as the app's other three dialogs. Radix's own focus trap and Escape-to-close came for free; returning focus to the trigger needed one small addition (`onCloseAutoFocus` + a ref capturing what was focused on open), since Radix's automatic version only knows about its own `Dialog.Trigger`, which this dialog can't use (the trigger button lives in a sibling component, `indicator-menu.tsx`). Verified by a vitest regression test (checked to fail against the unfixed code first) and a live Playwright test in real Chromium (`instruments.spec.ts`, folded into the existing indicator e2e test rather than a separate one, to avoid two tests mutating the one shared default layout concurrently) including a zero-serious/critical axe scan of the open dialog. |

## Performance (this machine, pure Python, synthetic data, `scripts/bench_indicators.py`)

| Measure (M6.277-M6.280) | Result |
|---|---|
| all 15 indicators over 10,000 bars | 0.12 s |
| all 15 indicators over 50,000 bars | 0.61 s |
| one live append on 5,000 bars | SMA 0.07 ms; RSI 7 ms; MACD 8 ms; DMI 9 ms |
| mid-history revision on 5,000 bars | SMA 3.5 ms; RSI 7 ms; DMI 10 ms; VWAP 4.5 ms |

The spec gives no numeric targets for these. The recursive cases are O(history); checkpoints (item 281) would
improve them and are not built.

## What is open, in order of what unblocks the most

1. External validation: install TA-Lib (test dependency, M6.145) and produce TradingView reference vectors.
2. Checkpoints and their cache (M6.74-6.76, 6.139-6.141, 6.236-6.240).
3. The live indicator WebSocket (M6.130-6.133, 6.202-6.206, 6.329-6.333).
4. Weekly / monthly / custom VWAP anchors and equity session anchors from M4 calendar data.
5. The chart library, then the indicator components, renderers, dialogs and the accessibility layer.
6. The M6 doctor (M6.348), documentation generation (M6.153, M6.341) and runbooks (M6.343-M6.344).

## TA-Lib parity (CLOSEOUT 06-01), run 2026-11-03

`tests/unit/indicators/test_talib_parity.py` (11 tests): the kernels over 1,500 bars of a seeded random walk
against TA-Lib 0.8.3 (dependency group `parity`: NumPy + TA-Lib, development only, installed by a plain
`uv sync`; lock diff: one package added, none changed). Break-checked: 7 deliberate kernel changes, 7 caught.

| Item | Status | Result |
|---|---|---|
| 74 RSI parity | PASS | exact (< 1e-9) over the whole series. **Finding**: for an all-flat window (avgGain + avgLoss == 0) TA-Lib 0.8.3 returns 50, not 0. M6.33 calls 0 "verified TA-Lib behavior" and says PLATFORM_V1 "matches current TA-Lib"; that describes an older release. The platform keeps its locked 0 (the spec decides the platform's value); the two agree again from the first move on (`test_rsi_of_a_flat_window_is_zero_here_but_fifty_in_ta_lib_0_8_3`) |
| 91 MACD parity | PASS* | the same formula with a different seed: the first valid bar is 25 here and 33 in TA-Lib for the MACD line (signal and histogram both 33), the values differ early (> 1e-3) and agree to 1e-9 from bar 200 on, for line, signal and histogram |
| 107 Bollinger parity | PASS | exact: upper, middle, lower (population deviation, ddof = 0) |
| 122 TR / ATR parity | PASS | exact |
| 138 Stochastic parity | PASS | exact for slow %K and %D (TA-Lib's first valid bar is 17; ours defines %K two bars earlier, not compared) |
| 180 DMI / ADX parity | PASS* | +DI, -DI and ADX start their Wilder smoothing from a different first value than TA-Lib: they differ early (> 1e-3) and agree to 1e-9 from bar 400 (DI) and 450 (ADX), the seed's weight decaying by (1 - 1/14) a bar |
| 190 ROC parity | PASS | exact |
| 199 OBV | PASS | exact under `TALIB_0_7_1`; under `PLATFORM_V1` the two differ by exactly the first bar's volume |
| SMA / EMA / WMA | PASS | exact (not numbered items) |
| 75 TradingView vector | OWNER (2026-11-06) | TradingView publishes no numeric vectors and none may be invented; the spec forbids claiming a match before a reference run passes (M6.3). The run is ready: `scripts/compare_tradingview.py` compares any indicator with a TradingView CSV export (OWNER-ACTIONS 12, one command). Until it has been run the platform makes no TradingView claim: `PLATFORM_V1` states the documented conventions and `TRADINGVIEW_V6_REFERENCE` is not offered |
| 156 VWAP reference comparison | PASS (2026-11-06) | TA-Lib has no VWAP; the oracle is an independent plain-Python reference in `tests/unit/indicators/test_vwap_anchors.py` (`reference_vwap`: sum(TP*V)/sum(V) restarted per group, compared with `pytest.approx(rel=1e-12)` for SESSION, WEEK, MONTH and a custom anchor, on the batch, checkpointed and service paths) |

## Checkpoints (CLOSEOUT 06-02), run 2026-11-06

`indicators/recursion.py` holds the recurrences of the recursive indicators as steppers (EMA, RMA, RSI, ATR,
MACD, DMI/ADX, OBV, VWAP) with a state that is plain JSON; `kernels.py` is built from them, so the batch
kernels and a run resumed from a checkpoint use the same arithmetic (the 183 earlier indicator tests and the
TA-Lib parity run were unchanged and pass). `indicators/checkpoints.py` saves that state every 1,024 bars
(M6.75; 64 in the tests), seals it with a SHA-256 fingerprint, files it in a bounded in-process store (a
derived cache, M6.74, never persisted) and refuses it when it does not fit (M6.76). `IncrementalIndicator`
takes the store and the series identity and resumes from the newest intact checkpoint BEFORE the changed bar.

Tests: `tests/unit/indicators/test_checkpoints.py` (104), `test_recursion_states.py` (32). Break-checked:
`scripts/mutation/breaks_checkpoints.json` (14 changes) and `breaks_recursion.json` (16): all caught.

| Item | Status | Evidence |
|---|---|---|
| 41 EMA checkpoint restore | PASS | `test_a_run_resumed_from_a_checkpoint_is_bit_identical_to_the_whole_run[ema]` and `test_revising_a_late_bar_resumes_from_a_checkpoint_and_equals_a_recalculation[ema]`: equal with `==`, not a tolerance |
| 56 RMA checkpoint restore | PASS | the same two tests for `rma` |
| 71 RSI checkpoint restore | PASS | the same for `rsi`; also `test_an_appended_bar_continues_from_the_newest_checkpoint` |
| 89 MACD checkpoint restore | PASS | the same for `macd` (three smoothers in one state) |
| 155 VWAP checkpoint restore | PASS | the same for `vwap` (the anchor and both sums are saved; a tuple anchor survives JSON) |
| 178 DMI/ADX checkpoint restore | PASS | the same for `dmi`; `atr`, `natr` and `obv` (both profiles) are covered by the same tests |
| 199 OBV checkpoint restore | PASS | the same for `obv`; `test_the_obv_profile_survives_a_checkpoint` |
| 281 checkpoint improvement measured | PASS | `test_checkpoints_do_less_work_than_a_full_recalculation`: a revision of bar 1,990 of 2,000 steps over 74 bars, not 2,000 (wall-clock timing is in `scripts/bench_indicators.py`) |
| 282 cache hit | PASS | `test_the_cache_is_hit_by_a_second_calculation_and_missed_by_a_different_one` (store statistics: hits, misses) |
| 283 corrupt checkpoint rejected | PASS | `test_a_checkpoint_changed_after_it_was_made_is_rejected`, `test_a_record_with_no_fingerprint_is_not_trusted`, the eight malformed-state cases and the 32 impossible-state cases in `test_recursion_states.py` |
| 284 process restart reseed | PASS | `test_after_a_restart_the_series_is_recalculated_from_the_bars_and_the_cache_refills` |
| 286 algorithm version invalidates cache | PASS | `test_a_new_algorithm_version_never_resumes_an_old_state` (and the verify check by case) |
| 287 M4 build invalidates cache | PASS | `test_a_new_build_finds_the_old_checkpoints_refuses_them_and_recalculates`, `test_seeding_again_drops_what_an_earlier_build_left_behind` |
| 288 memory bounded with 20 instances | PASS | `test_the_store_never_holds_more_than_its_bound_and_forgets_the_oldest`: twenty EMA instances over 2,000 bars, a store of 50 |
| M6.76 invalidation by revision / parameters / session / adjustment | PASS | `test_a_checkpoint_after_the_revised_bar_is_never_used_and_is_dropped`, `test_a_revision_of_the_very_bar_a_checkpoint_ends_on_does_not_use_that_checkpoint`, and the parametrised `test_a_checkpoint_of_another_calculation_is_refused_and_counted` (five reasons) |

## Live indicators (CLOSEOUT 06-03), run 2026-11-06

`indicators/live.py` is a `LiveIndicatorHub`: it seeds one `IncrementalIndicator` per distinct calculation
(instrument, timeframe, session policy, adjustment, spec hash) from the bars the application's loader reads
(`api/indicator_live.py`, through the same M4 query service as the REST route), receives every bar the market
bus publishes (`MarketDataBus.add_bar_observer`), and queues per-client messages: `indicator_subscription_ack`,
`indicator_update` (the newest bar), `indicator_invalidate` (an older bar changed: fetch from `from_time_ns`),
`indicator_resync` (state dropped: new M4 build, unknown bar, calculation failure, slow browser). The messages
travel on the SAME authenticated market-data socket (`api/market_ws.py`, never a second one). In the
browser, `MarketSocket.subscribeIndicators` / `useLiveIndicators` subscribe the chart's visible instances,
`applyIndicatorUpdate` merges each update into the calculation the chart holds, and anything that is not a clean
append is fetched again from the stored calculation; an instance the server refuses is named in the indicator
menu ("not updating live"), never silently dropped. The request of the stored calculation ends at the next UTC
midnight so live bars do not move its cache key.

Found by running it for real: the chart sends the price `source` inside `parameters` and the socket parser
rejected it (`ema: unknown parameter(s) ['source']`; fixed to follow the REST route, test added); the
production loader computed the pre-roll from unresolved parameters and raised `KeyError` for an instance without
an explicit `length` (the hub now hands the loader the resolved parameters).

Tests: backend `tests/unit/indicators/test_live_hub.py` (41), `tests/integration/test_indicator_ws.py` (21); web `market-socket-indicators.test.ts` (10),
`indicator-live.test.ts`, `use-live-indicators.test.tsx` (9), `price-chart.test.tsx` (3 added), e2e
`instruments.spec.ts` (1 added; it removes what it adds even when it fails). Break-checked:
`scripts/mutation/breaks_live_hub.json` (19 changes, all caught after 5 tests were added for the first misses),
`breaks_market_ws_indicators.json` (8; one equivalent survivor: copying `parameters` before removing `source`
only protects the client's own message object), `breaks_market_ws_build_check.json` (2), and the web files
`market-socket.ts` (11), `indicator-live.ts` (7), `use-live-indicators.ts` (7): all caught.

| Item | Status | Evidence |
|---|---|---|
| 216 subscribe instances | PASS | `test_a_chart_subscribes_its_instances_and_the_ack_says_which_run` (tests/unit/indicators/test_live_hub.py); `test_a_chart_subscribes_on_the_market_socket_and_receives_updates` (tests/integration/test_indicator_ws.py, real app + auth + bus); `e2e/instruments.spec.ts` "indicators subscribe live on the one market-data socket" (real browser, real API: `indicator_subscribe` sent, ack accepts the instance, none rejected) |
| 217 append bar | PASS | `test_an_appended_bar_gives_one_update_equal_to_a_fresh_calculation` (the pushed value equals a full recalculation); the browser side `applyIndicatorUpdate` appends (`indicator-live.test.ts`) |
| 218 same-bar revision | PASS | `test_a_newer_revision_of_the_newest_bar_is_one_update_and_equals_a_recalculation`; web: `replaces the newest point when the same bar is revised` |
| 219 stale revision ignored | PASS | `test_a_stale_or_repeated_revision_is_ignored_and_does_not_disturb_the_value`, `test_calculation_revisions_only_go_up`; web: `never merges a point older than the newest one` |
| 220 recursive downstream recompute | PASS | `test_a_revision_of_an_older_bar_is_one_invalidation_from_that_bar[ema/rsi/macd...]`: a revised older bar of a recursive indicator is ONE `indicator_invalidate` (not a hundred updates); the chart then fetches the stored calculation (`useLiveIndicators`: `fetches again when an older bar changed`) |
| 221 finite range invalidation | PASS | the same test for `sma` (finite window) and `obv` |
| 222 anchored recompute | PASS | `test_an_anchored_indicator_invalidates_too_and_a_newest_bar_updates_alone` (VWAP: older bar invalidates, newest bar updates and equals a fresh calculation) |
| 223 large invalidation message | PASS | the invalidation message is under 400 characters whatever the range (same parametrised test) |
| 224 reconnect resubscribe | PASS | `test_a_reconnecting_browser_subscribes_again_and_gets_the_same_state` (tests/unit/indicators/test_live_hub.py); `test_a_reconnecting_browser_subscribes_again_and_the_old_connection_left_nothing` (tests/integration/test_indicator_ws.py: the ended connection released its calculations); web `market-socket-indicators.test.ts` "subscribes every chart again after a reconnect and tells them the socket was away" and `fetches again ... the socket was away` |
| 225 build mismatch resync | PASS* | `test_a_changed_m4_build_resyncs_every_subscriber_and_drops_the_state` (tests/unit/indicators/test_live_hub.py) and `test_the_socket_asks_the_hub_whether_the_stored_bars_changed_and_the_browser_hears` (tests/integration/test_indicator_ws.py: the endpoint checks every 30 s and the browser receives `indicator_resync BUILD_CHANGED`); the probe digests only the seeded window (`test_the_build_probe_asks_about_the_seeded_window_even_after_live_bars_arrived`). PASS* because the application's own probe (`api/indicator_live.py`, reading M4 through `IndicatorService.load_bars`) has no PostgreSQL integration test of a build changing under a running state |
| 226 hidden instance releases compute | PASS | `test_hiding_an_instance_releases_its_calculation_and_the_rest_continue`, `test_releasing_one_chart_leaves_the_same_clients_other_chart_running`, `test_an_instance_the_browser_hides_is_released_and_stops_updating` (tests/integration/test_indicator_ws.py); e2e: removing the EMA sends `indicator_unsubscribe`; web: the hook subscribes only visible instances |
| 227 duplicate client spec can share cache/state | PASS | `test_two_clients_with_the_same_spec_share_one_calculation`; `test_the_price_source_may_travel_inside_the_parameters_as_it_does_for_the_rest_route` (two spellings of one spec are one state) |
| 228 one app WS only | PASS | indicator messages are handled by `api/market_ws.py` on the same authenticated `/api/v1/ws/market-data` socket; `MarketSocket.subscribeIndicators` uses the one socket (`market-socket-indicators.test.ts` "subscribes on the market-data socket itself, never on a second one"); the real-browser e2e asserts exactly one `/ws/market-data` socket for candles and indicators; an unauthenticated socket is refused by the endpoint's existing auth (`test_anonymous_and_garbage_cookie_connections_are_refused` in `test_market_data_ws.py`) |
| 285 source outage retains historical calculation | PASS | `test_a_source_outage_keeps_what_was_calculated_and_serves_the_live_bars`: with M4 unreadable a running state keeps its values and live bars still update it; a probe that cannot read M4 answers "no answer", never "changed" |

## VWAP anchors (CLOSEOUT 06-04), run 2026-11-06

`indicators/anchors.py` places every bar in a session from M4 data and the `anchor` parameter chooses how
coarse the anchor id is. The session day is the stored calendar's session date for U.S. equities
(`MarketDataQueryService.session_calendar_for`: the STORED rows for the bars' range, none means "no anchors", never
weekdays) or the UTC day for crypto; WEEK (Monday-start ISO week), MONTH, QUARTER and YEAR group those session days
by the exchange-local date; CUSTOM_TIMESTAMP (new parameter `anchor_time_s`) starts at the first bar at or after
the instant, and the bars before it have no value (state WARMUP) instead of being averaged into it. A bar outside
every stored session is refused by name; a daily bar takes the exchange-local date of its start. An anchored VWAP
reads back to where its first visible accumulation began (`preroll_seconds`: session 4 days, week 8, month 32,
quarter 93, year 367, custom: back to the instant) in both the REST service and the live loader. The REST route and
the live hub now choose anchors by the instrument's market, not by the session policy of the request (before this,
VWAP on the chart was unavailable for every market because the chart asks for REGULAR_ONLY).

Limits that remain, said plainly: (1) a very long anchor over a fine timeframe (a year of 1-minute bars) exceeds
the interactive bar limit, so the oldest part of that period is not read and the first values are of a partial
period; (2) the settings dialog shows `anchor_time_s` as a plain number of seconds (no date picker yet); (3) the
event anchors EARNINGS / DIVIDEND / SPLIT stay disabled as the spec says (M6.52); (4) a stored calendar must exist
for an equity (`market-data calendar-refresh`), otherwise VWAP says anchors are unavailable.

Tests: `tests/unit/indicators/test_vwap_anchors.py` (45), route tests (2 changed/added), `test_the_session_calendar_for_an_instrument_is_continuous_stored_or_absent`
(PostgreSQL), live hub (2 added), e2e (1 added). Break-checked: `scripts/mutation/breaks_vwap_anchors.json` (16) and
`_2` (3), `breaks_vwap_service.json` (5; two equivalent survivors: both fall through to the same error),
`breaks_vwap_incremental.json`, `breaks_vwap_before_anchor*.json` (4), `breaks_vwap_hub_anchors.json`,
`breaks_session_calendar_for.json` (4; one equivalent survivor: the one-week margin around the range is defensive).

| Item | Status | Evidence |
|---|---|---|
| 142 session reset | PASS | `test_session_anchors_change_at_the_session_not_at_utc_or_browser_midnight`, `test_vwap_resets_exactly_where_the_chosen_anchor_says[SESSION]` (tests/unit/indicators/test_vwap_anchors.py): the value equals a plain recalculation that restarts at each stored session |
| 143 weekly reset | PASS | `test_vwap_resets_exactly_where_the_chosen_anchor_says[WEEK]`, `test_weekly_vwap_continues_across_days_and_restarts_on_monday`, `test_the_anchor_groups_session_days_by_the_exchange_calendar` (Friday to Monday, two years' week 45 told apart); service: `test_a_weekly_vwap_in_the_middle_of_a_week_still_carries_the_weeks_earlier_bars` (the request reads back to the week's start) |
| 144 monthly reset | PASS | the same for `MONTH`; QUARTER and YEAR are in the same parametrised tests (the year boundary uses the SESSION's date: `test_the_year_boundary_is_the_sessions_date_not_the_utc_date`) |
| 145 custom timestamp anchor | PASS | `test_a_custom_anchor_starts_at_the_first_bar_at_or_after_the_instant` (a bar exactly at the instant is included), `test_the_bars_before_a_custom_anchor_are_not_averaged_into_it`, `test_a_custom_anchor_has_no_value_before_it_and_a_cumulative_one_from_it`, the same on the checkpointed path; the instant is the new parameter `anchor_time_s` (seconds, exact in JSON), required for CUSTOM_TIMESTAMP and refused for the others (`test_a_custom_anchor_needs_its_instant_and_no_other_anchor_takes_one`) |
| 150 regular vs extended separate | PASS | the session policy is part of the spec hash (`test_every_anchor_is_its_own_calculation_with_its_own_hash`); `test_an_extended_series_keeps_one_anchor_from_pre_market_to_after_market`; a REGULAR_ONLY series only ever contains regular bars (M4 view) |
| 151 browser timezone cannot reset | PASS | no timezone reaches the algorithm: anchors come from the stored calendar rows and the exchange zone (`test_the_us_clock_change_does_not_move_the_session_boundary`, `test_a_daily_bar_that_starts_before_utc_midnight_keeps_the_exchanges_date`) |
| 154 revision recomputes the anchor suffix | PASS | `test_a_revision_recomputes_only_the_anchor_suffix_and_equals_a_fresh_run` |
| 155 checkpoint / anchor restore | PASS | `test_a_run_resumed_from_a_checkpoint_equals_the_whole_run_for_every_anchor[SESSION/WEEK/MONTH]` (tuple anchors survive the saved state; asserts the run really resumed) |
| 248 VWAP overlay | PASS | `e2e/instruments.spec.ts` "VWAP draws on the chart from the server and the anchor choice changes it" (real browser, real API, BTC-USD: VWAP added, the server answers with points and no error, the page does not say anchors are unavailable); equities with a stored calendar: `test_vwap_follows_the_stored_session_calendar_and_the_chosen_anchor` (route, `tests/integration/test_indicator_routes.py`). Equity markets without stored sessions (BIST) still say so by name: `test_a_market_without_sessions_says_so_and_the_other_indicators_still_run` |

## Textual summary and stale data (CLOSEOUT 06-06), run 2026-11-06

`chart-accessibility.ts` (`chartSummary`, the keyboard model) is rendered since Step B (the chart region's description and
the polite live region). This step puts the indicators into it: `indicatorSentence` turns the legend rows into a
sentence (a bar with no value says "no value", never a zero; outputs are named only when an indicator has several), the
description and the Enter reading end with the latest values, and the keyboard reading of a bar carries the values at
that bar. While doing this the stale-data items 244 and 245 were tested for the first time and found a real defect
(a placeholder calculation of the previous instrument or timeframe was drawn on the new chart): fixed.

Break-checked (all caught): `indicator-legend.ts` (5 changes), `use-chart-keyboard.ts` (2), `price-chart.tsx` (summary
join, summary passed to the keyboard, indicator reading, the instrument / timeframe guard, the unavailable reason).

| Item | Status | Evidence |
|---|---|---|
| 241 IDOR mutate blocked | PASS | `test_another_users_layout_is_indistinguishable_from_a_missing_one` (`tests/integration/test_indicator_layouts_postgres.py`): another user's rename, add-instance and archive all answer 404 and leave the layout intact; every layout route takes the owner from the session (`api/routes/indicator_layouts.py`) |
| 242 instrument switch preserves layout | PASS | `keeps the chosen indicators when the instrument or the timeframe changes and calculates them again` (apps/web/src/features/chart/components/price-chart.test.tsx): the same instance (same id, same parameters) is requested for the new instrument; the layout is keyed by owner, not by instrument |
| 243 timeframe switch recalculates | PASS | the same test: switching to 1h sends a new request for 1h with the same instance |
| 244 no stale instrument data | PASS | `never draws another instrument's calculation that the query kept while loading` and `does not show another instrument's reason for having no indicators` (apps/web/src/features/chart/components/price-chart.test.tsx). Found while writing it: the calculation query keeps the previous answer as placeholder while the next loads, and the chart drew it on the new instrument; `price-chart.tsx` now draws a calculation only when its `instrument_id` and `timeframe` are the chart's |
| 245 no stale timeframe data | PASS | `never draws another timeframe's calculation that the query kept while loading` and `draws it again when the calculation of this instrument and timeframe arrives` (apps/web/src/features/chart/components/price-chart.test.tsx) |
| 274 crosshair indicator values in chart summary | PASS | the textual summary (the description of the chart region, and what Enter reads) ends with the latest indicator values, and each bar the arrow keys land on is read with the values the indicators had AT that bar: `puts the indicator values in the textual summary and in the reading of each bar (M6.274)` (apps/web/src/features/chart/components/price-chart.test.tsx); pure `indicatorSentence` (`indicator-legend.test.ts`, 4 tests: empty, latest vs bar, "no value" never a zero, several outputs); `use-chart-keyboard.test.tsx` (2 tests). The legend (261) still carries the pointer's values as DOM text and is still not a live region (275) |

## Version and architecture decisions (CLOSEOUT 06-08), run 2026-12-10

M6.345 and implementation Step 2 are now materialized rather than existing only as behavior spread across the codebase. `indicators/versions.py` is the dependency-light source of the frozen engine version, float64 numeric contract and compatibility-profile identifiers; the prior import paths remain compatibility re-exports. Ten accepted ADRs (`ADR-0107` through `ADR-0116`) record the exact M6 decisions named by the source: backend-canonical calculation, float64 derivation, versioned semantics, Wilder RMA, population Bollinger deviation, no silent gap fill, recursive revision recomputation, session VWAP resets, TA-Lib as a reference rather than runtime, and server-persisted layouts.

Verification: `test_versions.py` plus `test_registry_and_engine.py` (33 passed), focused Ruff, and focused mypy.

## Operator runbooks (CLOSEOUT 06-09), run 2026-12-10

All seven files required by M6.343 now exist under `docs/runbooks/`: parity debugging, live-state recovery, revision recomputation, gap-quality investigation, performance investigation, layout recovery, and adding a built-in indicator. Each identifies prerequisites, safe diagnostic commands, recovery/rollback and escalation. `adding-a-built-in-indicator.md` preserves the exact 20-step M6.344 procedure and the security boundary against dynamic/user-supplied formulas.

## Generated catalog and parity report (CLOSEOUT 06-10), run 2026-12-10

Step 42 and M6.153 now have deterministic outputs: `docs/generated/indicators.md` is produced from all 15 registry definitions plus complete formula/input/source metadata and backend rendering policy; `docs/generated/indicator-parity.md` records every algorithm's current TA-Lib or independent-reference status and explicitly refuses any TradingView claim. `scripts/generate_indicator_docs.py --check` detects absent or stale output. The focused documentation, TA-Lib, TradingView-tool and registry suites pass 59/59; focused Ruff and mypy pass.

## M06 doctor (CLOSEOUT 06-11), run 2026-12-10

`uv run --project apps/api trading-platform indicators doctor` implements the exact 24 M6.348 lines as failure-sensitive behavioral, schema, API, renderer, WebSocket, environment and generated-evidence probes. The live command reports 23 PASS, 1 WARN and 0 FAIL: the sole warning is the deliberately unclaimed TradingView equal-input comparison. JSON output confirms 24 checks, 0 failed and 1 warning. The complete indicator unit/integration slice passes 558/558 (including real PostgreSQL layout schema and the assistant's read-only indicator consumer); full indicator/API Ruff and mypy over 438 source files pass.
