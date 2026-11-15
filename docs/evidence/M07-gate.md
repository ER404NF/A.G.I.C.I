# M7 gate: test inventory (M7.120-M7.130), build order (M7.131), ADRs, runbooks and doctor (M7.132-M7.134)

Source: `spec/milestones/M07.md`. Written by the foundation closeout (`docs/prompts/foundation-closeout.md`,
item 07-01) on 2026-11-03. The spec numbers the test intentions 1-175 (M7.120 items 1-30, M7.121 31-55,
M7.122 56-68, M7.123 69-83, M7.124 84-95, M7.125 96-118, M7.126 119-130, M7.127 131-154, M7.129 155-163,
M7.130 164-175); M7.128 (visual regression) has no numbers and is listed by capture.

Legend: **PASS** = a named test was run and passed; **PASS\*** = run, with the caveat in the evidence
column; **OPEN** = not built or not verified, the closing step is named (07-Bxx or a CLOSEOUT row);
**OWNER** = only a person can do it. A row is never PASS because code "looks right".

Short names in the evidence column (all under `apps/web/src/features/drawings/` unless a path is given):
`core` = `drawing-core.test.ts`, `fib` = `drawing-fib-range.test.ts`, `proj` = `drawing-projection.test.ts`,
`layer` = `components/drawing-layer.test.tsx`, `snap` = `drawing-snap-visibility.test.ts`, `hist` =
`drawing-history.test.ts`, `work` = `drawing-workflow.test.ts`, `sync` = `drawing-sync.test.ts`, `svc` =
`apps/web/src/services/drawings.service.test.tsx`, `prim` =
`apps/web/src/features/chart/chart-engine/lwc-drawings-primitive.test.ts`, `API` =
`apps/api/tests/integration/test_drawings_postgres.py` (real PostgreSQL), `VAL` =
`apps/api/tests/unit/test_drawing_validation.py`.

Environment: Windows 11, PostgreSQL 18, Chromium through Playwright. Nothing is committed and CI has run
none of this.

| Part | Rows | PASS | PASS* | OPEN | OWNER | EXCLUDED |
|---|---|---|---|---|---|---|
| M7 rows (tests, build order, ADRs, runbooks, doctor) | 272 | 159 | 28 | 85 | 0 | 0 |

**M7 is not closed.** Geometry, Fibonacci domain formulas, magnet, range tools, persistence, versioning,
IDOR, state machine, selection, move/resize, text, copy/paste, hide/lock/z-order and live sync logic are
built and tested. Still missing, as the rows show: undo of create and delete (the code calls it a scope
decision, the spec lists it as a test), a Fibonacci level-settings editor, an accessible object tree and
live region, touch behaviour proven with real touch input, the shared app-level socket, price-basis
switching warnings, visual regression, the performance benchmark, the nine ADRs, the seven runbooks, the
doctor, and every Fibonacci comparison with a TradingView reference (no reference values are in the
repository and none is invented).

The 175 numbered items are one table per spec group; the rows after them are the M7.128 captures, the
45 build-order steps, the ADRs, runbooks and the 32 doctor lines.

## M7 rows (tests, build order, ADRs, runbooks, doctor)

### M7.120 Geometry (items 1-30)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | market -> pixel -> market roundtrip | **PASS** | drawing-time-axis.test.ts 'round-trips time -> position -> time exactly on bar times and near-exactly between'; prim 'projects a stored anchor back to pixels, the inverse of anchorAt (M7.9)' |
| 2 | horizontal line full width | **PASS** | core 'horizontal and vertical lines span the whole pane, a horizontal ray only to the right' |
| 3 | vertical line full height | **PASS** | core same test; proj 'a vertical line spans the pane height at its time and needs no price' |
| 4 | finite trend segment clipping | **PASS** | core 'keeps a segment inside, cuts one that crosses, drops one outside' |
| 5 | ray right boundary | **PASS** | core 'a ray reaches the right, left, up and down boundaries' |
| 6 | ray left/up/down boundary | **PASS** | core same test |
| 7 | zero-length ray rejected | **PASS** | core 'rejects a zero-length ray or line' |
| 8 | rectangle normalized, all drag directions | **PASS** | core 'normalises a rectangle drawn in every drag direction' |
| 9 | rectangle Shift square constraint | **PASS** | core 'Shift makes a square in the pointer quadrant' |
| 10 | arrowhead constant screen size | **PASS** | core 'has a constant screen size however long the arrow is' |
| 11 | text anchor follows pan | **PASS*** | text is a market-coordinate anchor re-projected on every paint (proj 'a text drawing measures its box and stays selectable when empty'); no test pans a chart |
| 12 | offscreen object culling | **PASS** | core 'culls what is entirely off-screen but keeps partly visible objects' |
| 13 | line hit test at the centre | **PASS** | core 'hits a line at its centre and inside the tolerance, and misses outside it' |
| 14 | line hit test outside tolerance | **PASS** | core same test |
| 15 | handle hit precedence over body | **PASS** | core 'a selected drawing gives its handle precedence over its body'; prim 'grabs a handle of the SELECTED drawing before its body' |
| 16 | locked drag blocked | **PASS** | core 'a locked object can be selected but never dragged'; layer 'a locked drawing cannot be dragged: no interactivity change, nothing saved' |
| 17 | body drag preserves relative anchor geometry | **PASS** | layer 'moving the whole drawing translates every anchor by the same pixel delta, and saves once on release' |
| 18 | anchor drag changes only the expected anchor | **PASS** | layer 'dragging a handle moves only that one anchor' |
| 19 | pointercancel reverts a draft drag | **PASS** | core 'one drag is exactly one commit with the original anchors, and pointercancel reverts'; layer 'a lost pointer (pointercancel) reverts the drag the same way Escape does' |
| 20 | one drag produces one undo command | **PASS** | layer 'Ctrl+Z reverts a drag to its pre-drag position, and Ctrl+Shift+Z redoes it'; core 'one drag is exactly one commit' |
| 21 | undo create | **OPEN** | layer 'placing or deleting a drawing is not undoable (a scope decision, not an oversight)' - the spec lists it as a test: 07-B1 makes create undoable |
| 22 | undo delete | **OPEN** | 07-B1 |
| 23 | undo move | **PASS** | layer 'Ctrl+Z reverts a drag to its pre-drag position'; hist 'undoes and redoes in order, and a new gesture clears the redo branch' |
| 24 | redo move | **PASS** | layer 'Ctrl+Z reverts a drag ..., and Ctrl+Shift+Z redoes it' |
| 25 | z-order hit selection topmost first | **PASS** | core 'selects the topmost drawing first and ignores hidden ones' |
| 26 | hidden drawing not rendered or hit | **PASS** | prim 'paints each drawing clipped to the pane, and skips hidden ones', 'does not hit a hidden drawing' |
| 27 | timeframe-hidden not rendered | **PASS** | layer 'hands the chart the drawings visible on this timeframe, with their stored options'; snap 'applies an inclusive min/max range and lets an explicit list override it' |
| 28 | global hide does not mutate the object | **PASS** | snap 'global hide hides everything without mutating any drawing' |
| 29 | raw/adjusted incompatibility behavior | **OPEN** | 07-B3 (price-basis switching warnings, M7.57-M7.58) |
| 30 | timezone change preserves timestamp | **PASS** | drawing-time-independence.test.ts 'no drawing module formats, converts or reads a zone-dependent date part' and 'the only Date a drawing module builds is rendered as UTC ISO text' (break-checked) |

### M7.121 Fibonacci retracement (items 31-55)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 31 | r=0 gives P0 | **PASS** | fib 'P(r) = P0 + r (P1 - P0): r=0 is P0 and r=1 is P1' |
| 32 | r=1 gives P1 | **PASS** | fib same test |
| 33 | r=.5 midpoint linear | **PASS** | fib same test (150 for 100..200) |
| 34 | r=.618 exact Decimal reference | **PASS** | fib same test ('161.8', '173.2115' with decimal strings) |
| 35 | descending anchors | **PASS** | fib 'supports levels below 0 and above 1 and a falling move' |
| 36 | reverse option | **PASS** | fib 'reverse swaps the EFFECTIVE endpoints and never the stored anchors' |
| 37 | negative ratio | **PASS** | fib 'supports levels below 0 and above 1 and a falling move' (-0.5 -> 50) |
| 38 | ratio > 1 | **PASS** | fib same test (1.618 -> 261.8) |
| 39 | duplicate custom ratios | **PASS** | fib 'allows duplicate, negative and >1 ratios but at most 24 valid levels' |
| 40 | 24-level UI cap profile | **PASS** | fib same test; VAL 'test_fibonacci_options' |
| 41 | hidden level not rendered | **PASS** | proj 'custom levels replace the defaults and hidden ones are not drawn' |
| 42 | custom label | **PASS** | fib 'custom text replaces the computed label' |
| 43 | show price | **PASS** | fib 'shows ratio, percent and a price rounded for DISPLAY only' |
| 44 | extend left | **PASS** | proj 'extending left runs each level to the pane left edge (M7.121 item 44)' (break-checked) |
| 45 | extend right | **PASS** | proj 'extending right runs each level to the pane edge' |
| 46 | log r=0 gives P0 | **PASS** | fib 'interpolates in ln(price) for positive prices' |
| 47 | log r=1 gives P1 | **PASS** | fib same test |
| 48 | log geometric midpoint | **PASS** | fib same test (200 for 100..400) |
| 49 | log rejects non-positive anchors | **PASS** | fib 'rejects log mode for non-positive prices instead of returning nonsense'; proj 'a log request on a non-positive price falls back to linear instead of crashing' |
| 50 | geometry survives zoom | **PASS** | proj 'the levels are prices: zooming the price scale moves lines, never the prices (M7.121 item 50)' |
| 51 | geometry survives timezone change | **PASS** | drawing-time-independence.test.ts (a drawing reads no display zone, so a zone change cannot alter its geometry); fib 'P(r) = P0 + r (P1 - P0) ...' is zone-free arithmetic |
| 52 | Fib two-anchor drag | **PASS*** | layer 'dragging a handle moves only that one anchor' (a trend line); no Fibonacci-specific drag test: 07-B2 |
| 53 | Fib level settings produce one undo command | **OPEN** | no level-settings editor exists, only the line/fill/text style form (layer 'a successful style save pushes an undo entry'): 07-B4 |
| 54 | export/import ratios lossless | **PASS*** | work 'round-trips through the strict importer with exact times' (ratio strings in the payload are not asserted separately): 07-B2 |
| 55 | exact TradingView reference fixture recorded before any compatibility claim | **OPEN** | 07-08: no reference values are in the repository; the project makes no parity claim (fib 'has the project default level sets (not claimed as TradingView presets)') |

### M7.122 Fibonacci extension (items 56-68)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 56 | exactly three anchors | **PASS** | core 'a one-point tool commits on the first click and a Fib extension needs three'; VAL 'test_anchor_counts_are_exact_for_every_tool' |
| 57 | r=0 gives P2 | **PASS** | fib 'P(r) = P2 + r (P1 - P0): r=1 is the retracement end plus the original move' |
| 58 | r=1 gives P2+(P1-P0) | **PASS** | fib same test |
| 59 | r=.618 hand calculation | **PASS** | fib 'supports a negative ratio and a ratio of 0.618 by hand (M7.122 items 59, 61)' (211.8) |
| 60 | descending move | **PASS** | fib same test ('a falling move projects down') |
| 61 | negative ratio | **PASS** | fib 'supports a negative ratio and a ratio of 0.618 by hand (M7.122 items 59, 61)'; 'custom extension levels keep their own ratios, hidden flag and order' (through `computeExtension`, break-checked) |
| 62 | ratio 1 | **PASS** | fib same test |
| 63 | reverse semantics documented and tested | **OPEN** | 07-B2 (the extension has no reverse test) |
| 64 | anchor 3 drag changes projected levels | **PASS*** | proj 'an extension needs three anchors and levels start from the third' (projection); drag path is generic |
| 65 | custom levels | **PASS** | fib 'custom extension levels keep their own ratios, hidden flag and order (M7.122 item 65)' |
| 66 | persistence reload | **PASS** | API 'test_fibonacci_options_and_text_are_stored'; Playwright 'drawing tools place, persist across a reload, and delete' |
| 67 | TradingView three-point reference comparison | **OPEN** | 07-08 |
| 68 | log mode disabled/unclaimed until verified | **PASS*** | fib 'has no log mode: the extension signature takes no mode, so log cannot be asked for (M7.122 item 68)' (a signature check; M7.42 says the 3-point log formula is not public) |

### M7.123 Magnet (items 69-83)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 69 | OFF free placement | **PASS** | snap 'OFF never snaps and returns the free coordinate'; prim 'does not snap while the magnet is OFF, the default' |
| 70 | WEAK inside threshold snaps | **PASS** | snap 'WEAK snaps only inside the radius: 12 px mouse, 18 px touch' |
| 71 | WEAK outside threshold free | **PASS** | snap same test; prim 'WEAK only snaps inside the radius; otherwise the free price stands' |
| 72 | STRONG snaps nearest OHLC | **PASS** | snap 'STRONG snaps to the closest OHLC point however far away' |
| 73 | nearest bar selection | **PASS** | snap 'the horizontal distance to the bar counts toward the radius'; core anchor snapping 'snaps to the nearer bar on either side of the midpoint' |
| 74 | high candidate | **PASS*** | snap 'STRONG snaps to the closest OHLC point ...' (which field is asserted per case; four separate cases are not named) |
| 75 | low candidate | **PASS*** | same |
| 76 | open candidate | **PASS*** | same |
| 77 | close candidate | **PASS*** | same |
| 78 | Ctrl/Cmd temporary inversion | **PASS** | snap 'Ctrl/Command inverts the current enablement without storing anything'; prim 'a held Ctrl/Cmd inverts the magnet for one call only' |
| 79 | hidden indicator not a snap candidate | **PASS** | snap 'snaps to visible indicator candidates only when enabled, and records provenance' |
| 80 | visible EMA snap candidate when enabled | **PASS** | snap same test |
| 81 | source revision does not silently move a persisted free price | **OPEN** | 07-B2 (backend: a bar revision never touches a stored anchor; API 'test_patch_only_touches_the_fields_that_were_sent' covers edits only) |
| 82 | touch threshold | **PASS** | snap 'WEAK snaps only inside the radius: 12 px mouse, 18 px touch' |
| 83 | no bar -> no snap | **PASS** | snap 'has no snap when there is no eligible bar'; prim 'never snaps a tool with no price axis, and leaves the anchor alone when the bar has no OHLC' |

### M7.124 Range tools (items 84-95)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 84 | positive price change | **PASS** | fib 'keeps the sign, computes percent exactly and guards a zero base' |
| 85 | negative price change | **PASS** | fib same test |
| 86 | percent denominator zero unavailable | **PASS** | fib same test |
| 87 | tick calculation exact | **PASS** | fib 'counts ticks only when the tick size is known and non-zero' |
| 88 | unknown tick size hides ticks | **PASS** | fib same test |
| 89 | bar count | **PASS** | fib 'reports elapsed wall-clock time and a signed bar count on the real bar sequence'; proj 'a date range ... reports elapsed time and BAR count' |
| 90 | elapsed time | **PASS** | fib same test |
| 91 | weekend elapsed wall time vs trading-bar count distinct | **PASS*** | fib same test (real bar sequence); a Friday-to-Monday case is not named: 07-B2 |
| 92 | complete volume sum | **PASS** | fib 'reports volume only for complete coverage and complete bars' |
| 93 | volume gap flagged incomplete | **PASS** | fib same test |
| 94 | combined date/price range | **PASS** | proj 'a date and price range shows both figures on separate lines' |
| 95 | reversed anchor order | **PASS*** | fib 'keeps the sign ...' (signed result); no test names reversed anchors: 07-B2 |

### M7.125 Persistence and API (items 96-118)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 96 | create each type | **PASS** | API 'test_every_one_of_the_thirteen_tools_is_created_and_read_back_exactly' (all 13 types, break-checked through the service mapping) |
| 97 | invalid anchor count 422 | **PASS** | API 'test_invalid_drawings_are_refused_and_nothing_is_stored'; VAL 'test_anchor_counts_are_exact_for_every_tool' |
| 98 | invalid finite number 422 | **PASS** | VAL 'test_anchor_values_are_never_coerced'; API same refusal test |
| 99 | invalid Fib ratio 422 | **PASS** | VAL 'test_fibonacci_options' |
| 100 | text too long 422 | **PASS** | VAL 'test_text_rules' |
| 101 | read own drawing | **PASS** | API 'test_create_round_trips_exact_values' |
| 102 | other user read denied | **PASS** | API 'test_idor_another_users_drawing_is_indistinguishable_from_missing' |
| 103 | other user update denied | **PASS** | API same test |
| 104 | other user delete denied | **PASS** | API same test |
| 105 | expected-version update | **PASS** | API 'test_patch_bumps_the_version_and_a_stale_write_is_a_409' |
| 106 | stale update 409 | **PASS** | API same test |
| 107 | soft delete | **PASS** | API 'test_delete_is_soft_and_versioned'; 'test_soft_deleted_rows_stay_in_the_table_for_recovery' |
| 108 | deleted excluded | **PASS** | API 'test_delete_is_soft_and_versioned' |
| 109 | layout scope | **PASS** | API 'test_instrument_and_scope_decide_what_a_view_sees' |
| 110 | global-symbol scope | **PASS** | API same test |
| 111 | chart scope | **PASS** | API same test |
| 112 | instrument isolation | **PASS** | API same test |
| 113 | style persistence | **PASS** | API 'test_style_lock_visibility_z_order_and_price_basis_are_stored_and_read_back' (style read back) |
| 114 | lock persistence | **PASS** | API same test (lock read back) |
| 115 | visibility persistence | **PASS** | API same test (hidden flag and the sorted explicit timeframes read back) |
| 116 | z-order persistence | **PASS** | API 'test_z_order_defaults_to_top_and_reorder_is_atomic_and_versioned' |
| 117 | price-basis persistence | **PASS** | API same test (`ADJUSTED:SPLIT_DIVIDEND` read back) |
| 118 | schema-version migration fixture | **PASS*** | no per-row schema version exists (M7.114: one GLOBAL `DRAWING_SCHEMA_VERSION` and `DRAWING_GEOMETRY_VERSION`, both 1, now declared in `drawings/validation.py` and checked equal to the web client's by tests/contract/test_drawing_versions.py); an older-version fixture has nothing to be older than until version 2 exists |

### M7.126 Live and cross-tab (items 119-130)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 119 | create event | **PASS** | layer 'a CREATE/UPDATE for a drawing not held locally fetches it and adds it to the list'; API 'test_committed_changes_are_announced_to_the_owners_open_sockets_only' |
| 120 | update event | **PASS** | layer 'an UPDATE newer than what we hold refetches and replaces the drawing' |
| 121 | delete event | **PASS** | layer 'a DELETE removes the drawing locally (no DELETE request of our own) and deselects it' |
| 122 | stale WS version ignored | **PASS** | layer 'an event at a version we already hold (our own echoed save) is ignored'; sync 'ignores the echo of our own save and any older event' |
| 123 | reconnect refetch | **PASS*** | layer 'a resync refetches the whole list'; reconnect trigger on the socket itself: 07-02 |
| 124 | same-instrument second tab updates | **PASS*** | client logic + a real WebSocket server test (API socket test); two real browser tabs: 07-B5 |
| 125 | different instrument unaffected | **PASS** | layer 'an event for a different instrument, or one that is not a drawing event, changes nothing'; sync 'ignores a drawing on another instrument' |
| 126 | layout-scope filtering | **OPEN** | 07-B5 |
| 127 | global-symbol propagation | **OPEN** | 07-B5 |
| 128 | conflict surfaces instead of overwrite | **PASS** | svc 'a version conflict says so in words and reloads the server copy'; work 'a conflict is its own state: refetch, block edits, resume only after the reload' |
| 129 | network failure shows unsaved | **PASS** | work 'retries a network failure with growing bounded backoff, then gives up honestly'; layer 'a failed save says so and keeps the list as the server has it' |
| 130 | retry success clears unsaved | **PASS** | work 'shows saved only after a successful save with nothing edited since' |

### M7.127 UI (items 131-154)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 131 | toolbar keyboard navigation | **PASS*** | layer 'offers every tool as a toggle button in a labelled toolbar' (buttons are tabbable; no arrow-key test): 07-B6 |
| 132 | arm tool | **PASS** | layer 'arming a tool shows it pressed and says what the next click does' |
| 133 | Escape cancel | **PASS** | layer 'Escape cancels a half-placed drawing and clears the preview' |
| 134 | keep-drawing mode | **PASS** | layer 'keep drawing leaves the tool armed for the next one'; core 'keep-drawing leaves the same tool armed after a commit' |
| 135 | select object | **PASS** | layer 'clicking a drawing selects it; clicking empty space deselects' |
| 136 | deselect | **PASS** | layer same test; 'Escape deselects but NEVER deletes a committed drawing' |
| 137 | context toolbar | **OPEN** | 07-B6 (the object list has the actions; no toolbar near the selection) |
| 138 | settings Apply | **PASS** | layer 'submitting sends only line fields by default, and a custom color once it is checked' |
| 139 | settings Cancel | **PASS** | layer 'Escape cancels the style edit WITHOUT deselecting the drawing' |
| 140 | Delete shortcut | **PASS** | layer 'Delete removes the selected drawing at once and asks the server with its version' |
| 141 | text edit does not trigger the Delete shortcut | **PASS** | layer 'Delete is left alone while typing in a text field'; work 'does not steal keys while typing, except Escape which cancels the edit' |
| 142 | undo/redo shortcuts | **PASS** | layer 'Ctrl+Z reverts a drag to its pre-drag position, and Ctrl+Shift+Z redoes it'; work 'maps every required shortcut' |
| 143 | duplicate | **PASS** | layer 'Duplicate creates an unlocked copy of a LOCKED drawing and selects it, without touching the original' |
| 144 | object tree hide | **PASS** | layer 'Hide sends the change and, if the drawing was selected, deselects it too' |
| 145 | object tree lock | **PASS** | layer 'Lock sends the change and does NOT touch the current selection' |
| 146 | object tree delete | **PASS** | layer 'Select and Delete work without a pointer' |
| 147 | object tree selects the canvas object | **PASS** | layer same test |
| 148 | mobile tool categories | **OPEN** | 07-B6 |
| 149 | touch placement | **PASS*** | layer 'passes the pointer kind to the chart when placing and when dragging' (pointer kind only; no real touch input): 07-B6 |
| 150 | touch handle drag | **PASS*** | prim 'a touch pointer has a larger grab radius than a mouse'; real touch drag: 07-B6 |
| 151 | pinch the chart when no handle is owned | **OPEN** | 07-B6 |
| 152 | no keyboard trap | **OPEN** | 07-B6 (Playwright) |
| 153 | accessible selected-object summary | **PASS*** | work 'describes the selection as plain text'; interaction-view 'describes the selected drawing, with a fallback'; the DOM live region and tree (M7.79, M7.100): 07-05 |
| 154 | reduced-motion behavior | **OPEN** | 07-B6 (the drawing layer animates nothing; recorded with the test) |

### M7.128 Visual regression (captures)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 128 | fixed fixture: trend line, ray, horizontal, vertical, rectangle, arrow, text, price range, date range, Fib retracement, Fib extension, selected handles | **OPEN** | 07-B7 (no drawing baseline exists in `visual.spec.ts-snapshots`) |
| 128 | dark and light theme | **OPEN** | 07-B7 |
| 128 | 1x and 2x device pixel ratio | **OPEN** | 07-B7 |
| 128 | desktop and narrow/mobile | **OPEN** | 07-B7 |

### M7.129 Performance (items 155-163)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 155 | 100 lines pan benchmark | **OPEN** | 07-B8 |
| 156 | 500 mixed drawings pan benchmark | **OPEN** | 07-B8 |
| 157 | 1000 load benchmark | **OPEN** | 07-B8 |
| 158 | 24-level Fib x 20 objects | **OPEN** | 07-B8 |
| 159 | hit-test 500 objects | **OPEN** | 07-B8 |
| 160 | selection drag 60 FPS target | **OPEN** | 07-B8 |
| 161 | object tree 1000 rows (virtualized if needed) | **OPEN** | 07-B8 |
| 162 | cross-tab update burst | **OPEN** | 07-B8 |
| 163 | no memory leak after add/remove 1000 objects | **OPEN** | 07-B8 |

### M7.130 Security (items 164-175)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 164 | text <script> rendered literally | **PASS** | text is painted on a canvas (drawing-canvas.test.ts 'paints text with a background box sized from the measured width, one line per row'); chart-compliance.test.ts 'no source writes raw HTML' |
| 165 | malicious CSS-like text inert | **PASS** | same: canvas text has no style interpretation |
| 166 | JSON prototype-pollution keys rejected or ignored | **PASS*** | work 'refuses the wrong instrument, version, garbage, and unknown fields' (importer); server models refuse unknown fields (API refusal test); a `__proto__` case is not named: 07-B2 |
| 167 | unknown drawing type rejected | **PASS** | drawing-mapper.test.ts 'skips a drawing type or scope this client does not know instead of guessing'; API 'test_invalid_drawings_are_refused_and_nothing_is_stored' |
| 168 | arbitrary pane role rejected | **PASS** | snap 'validates required identifiers and the v1 pane restriction'; VAL 'test_scope_and_basis' |
| 169 | arbitrary owner ID ignored | **PASS** | API 'test_idor_another_users_drawing_is_indistinguishable_from_missing'; 'test_a_drawing_cannot_reference_another_users_layout' |
| 170 | negative/absurd stroke width rejected | **PASS** | proj 'style width and dash are clamped and mapped'; VAL 'test_style_is_presentation_only' |
| 171 | giant Fib-level list rejected | **PASS** | fib 'allows duplicate, negative and >1 ratios but at most 24 valid levels'; VAL 'test_fibonacci_options' |
| 172 | NaN/Inf rejected | **PASS** | VAL 'test_anchor_values_are_never_coerced'; fib 'rounds, compares and rejects non-decimals' |
| 173 | no eval | **PASS** | chart-compliance.test.ts 'no source evaluates a string as code' (covers the drawings code) |
| 174 | import contains no executable code | **PASS*** | work 'refuses the wrong instrument, version, garbage, and unknown fields', 'validates every drawing and reports each problem with its position' (data only, strict) |
| 175 | IDOR suite passes | **PASS** | API 'test_idor_another_users_drawing_is_indistinguishable_from_missing', 'test_a_drawing_cannot_reference_another_users_layout' |

### M7.131 Implementation order (45 steps)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | verify M5 chart controller and M6 panes | **PASS*** | M05-gate.md and M06-gate.md list their open rows; the drawing layer attaches to the existing controller |
| 2 | drawing ADRs and schema versions | **OPEN** | no M7 ADR exists (nine are named in M7.132): 07-07 |
| 3 | canonical drawing types and anchors | **PASS** | core 'has all 13 v1 tools with the M7.6 placement counts'; anchor tests |
| 4 | strict backend validation | **PASS** | VAL (10 tests) |
| 5 | DB migration, repository, API | **PASS** | API (14 tests, real PostgreSQL) |
| 6 | optimistic versioning | **PASS** | API 'test_patch_bumps_the_version_and_a_stale_write_is_a_409' |
| 7 | frontend drawing store | **PASS** | svc (16 tests) |
| 8 | coordinate adapter around Lightweight Charts | **PASS** | prim; drawing-time-axis.test.ts |
| 9 | clipping primitives | **PASS** | core clipping tests |
| 10 | hit-testing primitives | **PASS** | core hit-testing tests |
| 11 | drawing state machine | **PASS** | core placement/cancel/commit tests |
| 12 | selection and handles | **PASS** | core, prim, drawing-canvas.test.ts 'shows handles only for the selected drawing, and for the draft being placed' |
| 13 | trend line | **PASS** | proj, layer |
| 14 | horizontal line | **PASS** | proj 'a horizontal line spans the pane at its price and needs no time' |
| 15 | vertical line | **PASS** | proj |
| 16 | ray and horizontal ray | **PASS** | proj, core |
| 17 | rectangle | **PASS** | proj, core |
| 18 | arrow | **PASS** | proj, core |
| 19 | text | **PASS** | proj, layer text tests |
| 20 | range calculations and tools | **PASS** | fib range tests; proj range tests |
| 21 | Fibonacci Decimal domain formulas | **PASS** | fib |
| 22 | Fibonacci retracement renderer and settings | **PASS*** | renderer: proj; level settings editor does not exist: 07-B4 |
| 23 | Fibonacci extension renderer and settings | **PASS*** | renderer: proj; level settings editor: 07-B4 |
| 24 | magnet OFF/WEAK/STRONG | **PASS** | snap, prim |
| 25 | integrate M6 overlay snap candidates | **PASS** | snap 'snaps to visible indicator candidates only when enabled' |
| 26 | lock and hide | **PASS** | layer lock/hide tests |
| 27 | timeframe visibility | **PASS** | snap, layer |
| 28 | z-order | **PASS** | hist z-order tests; API reorder test |
| 29 | undo/redo | **PASS*** | move, resize and text edit only: create and delete are not undoable (07-B1) |
| 30 | duplicate and copy/paste | **PASS** | hist clone/clipboard tests; layer Copy/Paste/Duplicate tests |
| 31 | object tree | **PASS*** | a plain list with actions exists; the accessible tree (M7.100) does not: 07-05 |
| 32 | server autosave mutation flow | **PASS** | work 'a committed gesture saves immediately, typing is debounced'; svc update/remove |
| 33 | app-WS cross-tab sync | **PASS*** | server hub and client decision logic tested; one shared app-level socket: 07-02 |
| 34 | dirty, offline and conflict states | **PASS** | work state-machine tests |
| 35 | scope synchronization | **PASS*** | instrument scope only; layout and global-symbol propagation: 07-B5 |
| 36 | screenshot behavior | **OPEN** | 07-B9 (drawings in an exported screenshot, with the M5.262 attribution) |
| 37 | accessibility DOM summary | **OPEN** | 07-05 |
| 38 | touch ergonomics | **OPEN** | 07-B6 |
| 39 | geometry and property tests | **PASS*** | geometry tests above; no property-based tests: 07-B2 |
| 40 | Fib TradingView reference comparison | **OPEN** | 07-08 |
| 41 | visual regression | **OPEN** | 07-B7 |
| 42 | performance benchmark | **OPEN** | 07-B8 |
| 43 | security and IDOR suite | **PASS** | see M7.130 rows |
| 44 | M7 doctor | **OPEN** | 07-07 |
| 45 | close M7 only after the required gates pass | **OPEN** | this file: M7 is not closed |

### M7.132 ADRs (nine named)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | m7-market-coordinate-drawing-model | **OPEN** | 07-07 |
| 2 | m7-lightweight-charts-series-primitives | **OPEN** | 07-07 |
| 3 | m7-drawing-state-machine | **OPEN** | 07-07 |
| 4 | m7-decimal-fibonacci-geometry | **OPEN** | 07-07 |
| 5 | m7-optimistic-drawing-versioning | **OPEN** | 07-07 |
| 6 | m7-session-local-undo-redo | **OPEN** | 07-07 |
| 7 | m7-raw-adjusted-drawing-price-basis | **OPEN** | 07-07 |
| 8 | m7-magnet-snap-contract | **OPEN** | 07-07 |
| 9 | m7-server-persisted-drawings | **OPEN** | 07-07 |

### M7.133 Runbooks (seven named)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | drawing-persistence-recovery | **OPEN** | 07-07 |
| 2 | drawing-version-conflict | **OPEN** | 07-07 |
| 3 | drawing-coordinate-debugging | **OPEN** | 07-07 |
| 4 | drawing-hit-test-debugging | **OPEN** | 07-07 |
| 5 | fibonacci-parity-debugging | **OPEN** | 07-07 |
| 6 | drawing-websocket-resync | **OPEN** | 07-07 |
| 7 | adding-a-drawing-tool | **OPEN** | 07-07 |

### M7.134 Doctor (32 lines; the command does not exist yet)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | drawing schema version | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; VAL covers the validator |
| 2 | geometry version | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; no geometry-version constant is asserted anywhere |
| 3 | DB migration | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; alembic check + API tests |
| 4 | drawing API | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; API tests |
| 5 | IDOR authorization | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; API IDOR tests |
| 6 | optimistic version conflicts | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; API 409 test |
| 7 | coordinate adapter | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; drawing-time-axis, prim tests |
| 8 | drawing state machine | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; core tests |
| 9 | primitive renderer | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; prim, drawing-canvas tests |
| 10 | hit testing | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; core, prim tests |
| 11 | selection handles | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; core, prim tests |
| 12 | trend line | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; proj, core tests |
| 13 | ray | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; core tests |
| 14 | horizontal/vertical lines | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; proj, core tests |
| 15 | rectangle | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; core tests |
| 16 | arrow | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; core tests |
| 17 | text | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; proj, layer tests |
| 18 | range tools | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; fib range tests |
| 19 | Fibonacci retracement | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; fib tests |
| 20 | Fibonacci extension | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; fib tests |
| 21 | magnet modes | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; snap tests |
| 22 | lock/hide | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; layer, snap tests |
| 23 | timeframe visibility | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; snap tests |
| 24 | undo/redo | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; hist, layer tests |
| 25 | z-order | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; hist, API tests |
| 26 | object tree | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; layer tests |
| 27 | cross-tab sync | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; sync, layer, API socket tests |
| 28 | accessibility | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; none yet |
| 29 | touch suite | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; none yet |
| 30 | visual regression | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; none yet |
| 31 | performance benchmark | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; none yet |
| 32 | TradingView Fib parity report (PASS/WARN) | **OPEN** | 07-07: `trading-platform drawings doctor` is not built; no reference exists |


## Closing steps named above

| Step | What | Rows it closes |
|---|---|---|
| 07-B1 | Make create and delete undoable. The code's own reason for leaving them out is real (use-drawing-interaction.ts): the server assigns a new id on every create, so undoing a delete or redoing an undone create cannot restore the same id. It needs a command that remembers which server id currently stands for the drawing (an id remap across undo/redo, version numbers and the cross-tab events); a failed save invalidates its entry as move does | 21, 22; step 29 |
| 07-B2 | Remaining small tests that need no new feature (the rest of this step was done 2026-11-03): a pan test for text anchors, Fibonacci-specific drag, ratio round trip through export/import, the extension's reverse semantics (not implemented: the spec's meaning has to be settled first), Friday-to-Monday range, reversed anchors, a stored anchor untouched by a bar revision, a `__proto__` import | 11, 52, 54, 63, 81, 91, 95, 166; step 39 |
| 07-B3 | Price-basis switching warnings (M7.57-M7.58) | 29 |
| 07-B4 | Fibonacci level-settings editor (one undo command per apply) | 53; steps 22, 23 |
| 07-B5 | Layout-scope and global-symbol event filtering; two real browser tabs | 124, 126, 127; step 35 |
| 07-B6 | UI behaviour: toolbar arrow keys, context toolbar, mobile tool categories, real touch placement/drag/pinch, no keyboard trap, reduced motion | 131, 137, 148-152, 154; step 38 |
| 07-B7 | Visual baselines for the M7.128 fixture (dark/light, 1x/2x, desktop/narrow) | M7.128 rows; step 41 |
| 07-B8 | Performance benchmarks (M7.129) | 155-163; step 42 |
| 07-B9 | Drawings in the screenshot export | step 36 |
| 07-02 | Shared app-level socket | 123; step 33 |
| 07-05 | Accessible object tree and live region | 153; steps 31, 37 |
| 07-07 | The nine ADRs, seven runbooks and the doctor | M7.132-M7.134 rows; step 2, 44 |
| 07-08 | TradingView Fibonacci reference comparison, only from values a person can cite | 55, 67; step 40 |
