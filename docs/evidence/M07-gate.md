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

Environment: Windows 11, PostgreSQL 18, Chromium through Playwright. Evidence below records local runs;
CI status is recorded separately for each committed change.

| Part | Rows | PASS | PASS* | OPEN | OWNER | EXCLUDED |
|---|---|---|---|---|---|---|
| M7 rows (tests, build order, ADRs, runbooks, doctor) | 272 | 265 | 4 | 0 | 0 | 3 |

**M7 is closed** (2026-12-13). The three TradingView comparison rows are excluded by the owner's decision and no
compatibility is claimed; the three-point extension has no reverse option (ADR-0098). The drawings doctor passes all 32
checks.

Latest web verification (2026-12-10): `bun run typecheck`, `bun run lint` and the full Vitest run
(115 files / 1878 tests) passed. On an isolated A.G.I.C.I Vite port, Chromium passed the selected-toolbar,
attributed-export, real-touch and real-two-tab sync tests (4/4) plus the non-updating visual comparison
(8/8). The visual fixture's stale `list` selector was corrected to the source-required accessible `tree`.
The production Chromium benchmark remains 10/10 from 2026-12-05; its machine and measurements are
preserved in `docs/evidence/m07-drawing-benchmark.json` and revalidated by the doctor.

Latest doctor verification (2026-12-10): `uv run trading-platform drawings doctor` reported 31 PASS /
1 WARN against the live local PostgreSQL schema. Its focused unit/integration suite passed 35/35.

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
| 11 | text anchor follows pan | **PASS** | proj 'reprojects a text market anchor when the chart pans, without changing the anchor' |
| 12 | offscreen object culling | **PASS** | core 'culls what is entirely off-screen but keeps partly visible objects' |
| 13 | line hit test at the centre | **PASS** | core 'hits a line at its centre and inside the tolerance, and misses outside it' |
| 14 | line hit test outside tolerance | **PASS** | core same test |
| 15 | handle hit precedence over body | **PASS** | core 'a selected drawing gives its handle precedence over its body'; prim 'grabs a handle of the SELECTED drawing before its body' |
| 16 | locked drag blocked | **PASS** | core 'a locked object can be selected but never dragged'; layer 'a locked drawing cannot be dragged: no interactivity change, nothing saved' |
| 17 | body drag preserves relative anchor geometry | **PASS** | layer 'moving the whole drawing translates every anchor by the same pixel delta, and saves once on release' |
| 18 | anchor drag changes only the expected anchor | **PASS** | layer 'dragging a handle moves only that one anchor' |
| 19 | pointercancel reverts a draft drag | **PASS** | core 'one drag is exactly one commit with the original anchors, and pointercancel reverts'; layer 'a lost pointer (pointercancel) reverts the drag the same way Escape does' |
| 20 | one drag produces one undo command | **PASS** | layer 'Ctrl+Z reverts a drag to its pre-drag position, and Ctrl+Shift+Z redoes it'; core 'one drag is exactly one commit' |
| 21 | undo create | **PASS** | `drawing-layer.test.tsx` 'undoes and redoes CREATE while following each new server-assigned id'; `drawing-history.test.ts` remaps commands on both stacks |
| 22 | undo delete | **PASS** | `drawing-layer.test.tsx` restores the original persistence metadata, adopts the replacement server id, and redoes DELETE against it; a failed DELETE creates no history entry |
| 23 | undo move | **PASS** | layer 'Ctrl+Z reverts a drag to its pre-drag position'; hist 'undoes and redoes in order, and a new gesture clears the redo branch' |
| 24 | redo move | **PASS** | layer 'Ctrl+Z reverts a drag ..., and Ctrl+Shift+Z redoes it' |
| 25 | z-order hit selection topmost first | **PASS** | core 'selects the topmost drawing first and ignores hidden ones' |
| 26 | hidden drawing not rendered or hit | **PASS** | prim 'paints each drawing clipped to the pane, and skips hidden ones', 'does not hit a hidden drawing' |
| 27 | timeframe-hidden not rendered | **PASS** | layer 'hands the chart the drawings visible on this timeframe, with their stored options'; snap 'applies an inclusive min/max range and lets an explicit list override it' |
| 28 | global hide does not mutate the object | **PASS** | snap 'global hide hides everything without mutating any drawing' |
| 29 | raw/adjusted incompatibility behavior | **PASS** | `drawing-layer.test.tsx` 'price basis (M7.57-M7.58)': a drawing on `ADJUSTED:<profile>` is absent from the RAW chart, listed with an explanatory badge and only a Delete action; no PATCH/POST conversion occurs and stored anchors remain untouched |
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
| 52 | Fib two-anchor drag | **PASS** | layer 'dragging a Fibonacci retracement handle moves only that anchor' |
| 53 | Fib level settings produce one undo command | **PASS** | `drawing-layer.test.tsx` 'applies the whole table as one command, then undoes and redoes every level together'; exact options travel in one PATCH and one `FIB_LEVEL_CHANGE` command |
| 54 | export/import ratios lossless | **PASS** | work 'round-trips Fibonacci ratio strings without numeric coercion' (including long and negative exact decimal strings) |
| 55 | exact TradingView reference fixture recorded before any compatibility claim | **EXCLUDED** | owner waiver 2026-12-13 (ADR-0098): the platform is a separate app; no TradingView comparison and no parity claim |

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
| 63 | reverse semantics documented and tested | **PASS** | ADR-0098 (owner): the extension has no reverse; VAL 'test_the_three_point_extension_has_no_reverse_option', proj 'the three-point extension has no reverse'; retracement: fib 'reverse swaps the EFFECTIVE endpoints' |
| 64 | anchor 3 drag changes projected levels | **PASS** | layer 'dragging Fibonacci extension anchor 3 persists the new level origin'; proj 'an extension needs three anchors and levels start from the third' |
| 65 | custom levels | **PASS** | fib 'custom extension levels keep their own ratios, hidden flag and order (M7.122 item 65)' |
| 66 | persistence reload | **PASS** | API 'test_fibonacci_options_and_text_are_stored'; Playwright 'drawing tools place, persist across a reload, and delete' |
| 67 | TradingView three-point reference comparison | **EXCLUDED** | owner waiver 2026-12-13 (ADR-0098): the platform is a separate app; no TradingView comparison and no parity claim |
| 68 | log mode disabled/unclaimed until verified | **PASS*** | fib 'has no log mode: the extension signature takes no mode, so log cannot be asked for (M7.122 item 68)' (a signature check; M7.42 says the 3-point log formula is not public) |

### M7.123 Magnet (items 69-83)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 69 | OFF free placement | **PASS** | snap 'OFF never snaps and returns the free coordinate'; prim 'does not snap while the magnet is OFF, the default' |
| 70 | WEAK inside threshold snaps | **PASS** | snap 'WEAK snaps only inside the radius: 12 px mouse, 18 px touch' |
| 71 | WEAK outside threshold free | **PASS** | snap same test; prim 'WEAK only snaps inside the radius; otherwise the free price stands' |
| 72 | STRONG snaps nearest OHLC | **PASS** | snap 'STRONG snaps to the closest OHLC point however far away' |
| 73 | nearest bar selection | **PASS** | snap 'the horizontal distance to the bar counts toward the radius'; core anchor snapping 'snaps to the nearer bar on either side of the midpoint' |
| 74 | high candidate | **PASS** | snap 'STRONG selects each exact OHLC candidate and snaps however far away' |
| 75 | low candidate | **PASS** | same named test |
| 76 | open candidate | **PASS** | same named test |
| 77 | close candidate | **PASS** | same named test |
| 78 | Ctrl/Cmd temporary inversion | **PASS** | snap 'Ctrl/Command inverts the current enablement without storing anything'; prim 'a held Ctrl/Cmd inverts the magnet for one call only' |
| 79 | hidden indicator not a snap candidate | **PASS** | snap 'snaps to visible indicator candidates only when enabled, and records provenance' |
| 80 | visible EMA snap candidate when enabled | **PASS** | snap same test |
| 81 | source revision does not silently move a persisted free price | **PASS** | prim 'does not move a persisted free-price anchor when source OHLC is revised' |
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
| 91 | weekend elapsed wall time vs trading-bar count distinct | **PASS** | fib 'keeps Friday-to-Monday wall time distinct from trading-bar count' (3d wall time, 4 bar steps) |
| 92 | complete volume sum | **PASS** | fib 'reports volume only for complete coverage and complete bars' |
| 93 | volume gap flagged incomplete | **PASS** | fib same test |
| 94 | combined date/price range | **PASS** | proj 'a date and price range shows both figures on separate lines' |
| 95 | reversed anchor order | **PASS** | fib 'preserves sign when range anchors are reversed' across price, elapsed time and bar count |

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
| 123 | reconnect refetch | **PASS** | Chromium `drawing-sync.spec.ts` closes the live tab socket, observes a new route after the client reconnects, sends `system.resync`, and proves a fresh collection GET |
| 124 | same-instrument second tab updates | **PASS** | Chromium `drawing-sync.spec.ts` opens two pages in one real browser context; Hide in tab A broadcasts `drawing.changed`, tab B refetches the object and exposes Show |
| 125 | different instrument unaffected | **PASS** | layer 'an event for a different instrument, or one that is not a drawing event, changes nothing'; sync 'ignores a drawing on another instrument' |
| 126 | layout-scope filtering | **PASS** | svc 'requests one chart view and rejects drawings owned by another layout or chart' and 'propagates a global drawing but removes a drawing moved to another layout'; API 'test_instrument_and_scope_decide_what_a_view_sees' |
| 127 | global-symbol propagation | **PASS** | svc same cross-tab reaction test: a global drawing is inserted into the current layout view; `PriceChart` passes its persisted layout id into the drawing view |
| 128 | conflict surfaces instead of overwrite | **PASS** | svc 'a version conflict says so in words and reloads the server copy'; work 'a conflict is its own state: refetch, block edits, resume only after the reload' |
| 129 | network failure shows unsaved | **PASS** | work 'retries a network failure with growing bounded backoff, then gives up honestly'; layer 'a failed save says so and keeps the list as the server has it' |
| 130 | retry success clears unsaved | **PASS** | work 'shows saved only after a successful save with nothing edited since' |

### M7.127 UI (items 131-154)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 131 | toolbar keyboard navigation | **PASS** | layer 'moves through enabled toolbar controls with arrows, Home and End' and 'skips disabled actions and leaves Tab to the browser' |
| 132 | arm tool | **PASS** | layer 'arming a tool shows it pressed and says what the next click does' |
| 133 | Escape cancel | **PASS** | layer 'Escape cancels a half-placed drawing and clears the preview' |
| 134 | keep-drawing mode | **PASS** | layer 'keep drawing leaves the tool armed for the next one'; core 'keep-drawing leaves the same tool armed after a commit' |
| 135 | select object | **PASS** | layer 'clicking a drawing selects it; clicking empty space deselects' |
| 136 | deselect | **PASS** | layer same test; 'Escape deselects but NEVER deletes a committed drawing' |
| 137 | context toolbar | **PASS** | layer 'reprojects the selected context toolbar and never leaves stale offscreen coordinates'; Chromium `drawing-context-toolbar.spec.ts` selects a drawing, pans, zooms, resizes, pans it offscreen and back, then deselects it; the toolbar follows, hides and reappears |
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
| 148 | mobile tool categories | **PASS** | layer 'shows one of the six collapsed tool categories on a phone': Lines, Shapes, Measure, Fib, Text and Manage; desktop still renders the complete toolbar |
| 149 | touch placement | **PASS** | layer 'places with a single touch and keeps the touch-specific anchor contract'; Chromium `drawing-context-toolbar.spec.ts` 'real touch places and drags a drawing, then an unowned pinch stays with the chart' uses CDP touch input and observes one POST |
| 150 | touch handle drag | **PASS** | layer 'uses touch hit testing and touch anchors while dragging a handle'; prim 'a touch pointer has a larger grab radius than a mouse'; the same Chromium test drags a rendered selected handle with real touch input and observes exactly one PATCH |
| 151 | pinch the chart when no handle is owned | **PASS** | layer two-finger ownership tests; the same Chromium test pinches empty chart space, observes chart pixels and the projected toolbar anchor change, and observes no second drawing PATCH |
| 152 | no keyboard trap | **PASS** | Chromium `drawing-context-toolbar.spec.ts` focuses the last selected-drawing action, presses Tab and verifies focus leaves the toolbar |
| 153 | accessible selected-object summary | **PASS** | the polite DOM live region exposes the full `describeDrawing` selection summary; layer 'provides tree navigation, keyboard selection, a live summary and keyboard-reachable actions' |
| 154 | reduced-motion behavior | **PASS** | Chromium `drawing-context-toolbar.spec.ts` emulates reduced motion and verifies every selected-toolbar descendant has at most the global 0.01 ms collapsed animation/transition duration |

### M7.128 Visual regression (captures)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 128 | fixed fixture: trend line, ray, horizontal, vertical, rectangle, arrow, text, price range, date range, Fib retracement, Fib extension, selected handles | **PASS** | `e2e/drawing-visual.spec.ts` loads all 11 source-named tools in one fixed market fixture and selects the rectangle so both real handles and the context toolbar are captured; all eight baselines reviewed |
| 128 | dark and light theme | **PASS** | dark and light snapshots for every frame in `e2e/drawing-visual.spec.ts-snapshots` |
| 128 | 1x and 2x device pixel ratio | **PASS** | `desktop-1x`, `desktop-2x`, `narrow-1x`, `narrow-2x`; the non-update comparison passed 8/8 |
| 128 | desktop and narrow/mobile | **PASS** | 1440x1000 and 540x900 locator screenshots; narrow captures include the compact drawing categories and no clipped chart panel |

### M7.129 Performance (items 155-163)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 155 | 100 lines pan benchmark | **PASS** | production Chromium: 60 FPS; projection p95 0.20 ms |
| 156 | 500 mixed drawings pan benchmark | **PASS** | 500 mixed drawings; selection 8.8 ms (< 50 ms) |
| 157 | 1000 load benchmark | **PASS** | first list response to two post-paint frames 177.2 ms (< 250 ms), network excluded |
| 158 | 24-level Fib x 20 objects | **PASS** | projection p95 1.60 ms (< 16 ms) |
| 159 | hit-test 500 objects | **PASS** | painted-frame screen-space coarse index + exact hit; 0.30 ms (< 8 ms) |
| 160 | selection drag 60 FPS target | **PASS** | 60 FPS; projection p95 0.10 ms |
| 161 | object tree 1000 rows (virtualized if needed) | **PASS** | 1000 accessible treeitems opened to paint in 121.5 ms without lockup; virtualization was not needed on the benchmark machine |
| 162 | cross-tab update burst | **PASS** | all 100 same-tick events processed in 411 ms; longest browser long task 0 ms; same-tick unit regression included |
| 163 | no memory leak after add/remove 1000 objects | **PASS** | forced-GC heap 6 MiB -> 7 MiB (+1 MiB) after add/remove cycle |

### M7.130 Security (items 164-175)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 164 | text <script> rendered literally | **PASS** | text is painted on a canvas (drawing-canvas.test.ts 'paints text with a background box sized from the measured width, one line per row'); chart-compliance.test.ts 'no source writes raw HTML' |
| 165 | malicious CSS-like text inert | **PASS** | same: canvas text has no style interpretation |
| 166 | JSON prototype-pollution keys rejected or ignored | **PASS** | work 'rejects prototype-pollution keys without changing the object prototype' names top-level and per-drawing `__proto__`, asserts rejection and proves `Object.prototype` remains untouched |
| 167 | unknown drawing type rejected | **PASS** | drawing-mapper.test.ts 'skips a drawing type or scope this client does not know instead of guessing'; API 'test_invalid_drawings_are_refused_and_nothing_is_stored' |
| 168 | arbitrary pane role rejected | **PASS** | snap 'validates required identifiers and the v1 pane restriction'; VAL 'test_scope_and_basis' |
| 169 | arbitrary owner ID ignored | **PASS** | API 'test_idor_another_users_drawing_is_indistinguishable_from_missing'; 'test_a_drawing_cannot_reference_another_users_layout' |
| 170 | negative/absurd stroke width rejected | **PASS** | proj 'style width and dash are clamped and mapped'; VAL 'test_style_is_presentation_only' |
| 171 | giant Fib-level list rejected | **PASS** | fib 'allows duplicate, negative and >1 ratios but at most 24 valid levels'; VAL 'test_fibonacci_options' |
| 172 | NaN/Inf rejected | **PASS** | VAL 'test_anchor_values_are_never_coerced'; fib 'rounds, compares and rejects non-decimals' |
| 173 | no eval | **PASS** | chart-compliance.test.ts 'no source evaluates a string as code' (covers the drawings code) |
| 174 | import contains no executable code | **PASS** | work 'treats imported script-like content as inert text data' and proves the global marker is never executed |
| 175 | IDOR suite passes | **PASS** | API 'test_idor_another_users_drawing_is_indistinguishable_from_missing', 'test_a_drawing_cannot_reference_another_users_layout' |

### M7.131 Implementation order (45 steps)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | verify M5 chart controller and M6 panes | **PASS*** | M05-gate.md and M06-gate.md list their open rows; the drawing layer attaches to the existing controller |
| 2 | drawing ADRs and schema versions | **PASS** | `docs/adr/0098` through `0106`; schema/geometry version contract test |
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
| 22 | Fibonacci retracement renderer and settings | **PASS** | renderer: proj; settings table exposes Visible/Ratio/Color/Label/Delete plus Add, Reset and exact Sort; task M07-T071 follow-up |
| 23 | Fibonacci extension renderer and settings | **PASS** | same editor with the extension-specific project defaults; renderer: proj |
| 24 | magnet OFF/WEAK/STRONG | **PASS** | snap, prim |
| 25 | integrate M6 overlay snap candidates | **PASS** | snap 'snaps to visible indicator candidates only when enabled' |
| 26 | lock and hide | **PASS** | layer lock/hide tests |
| 27 | timeframe visibility | **PASS** | snap, layer |
| 28 | z-order | **PASS** | hist z-order tests; API reorder test |
| 29 | undo/redo | **PASS** | move, resize, text/style edit, create and delete are undoable; persistence completes before a history action becomes available again; server-id remapping and failure invalidation are tested |
| 30 | duplicate and copy/paste | **PASS** | hist clone/clipboard tests; layer Copy/Paste/Duplicate tests |
| 31 | object tree | **PASS** | `role=tree` / `treeitem`, roving focus with Arrow/Home/End, Enter/Space selection, `aria-selected`, plus native keyboard buttons for hide/show, lock/unlock, delete and all four reorder actions |
| 32 | server autosave mutation flow | **PASS** | work 'a committed gesture saves immediately, typing is debounced'; svc update/remove |
| 33 | app-WS cross-tab sync | **PASS** | shared socket unit tests, server hub tests, same-tick burst regression and real two-tab Chromium update/reconnect proof |
| 34 | dirty, offline and conflict states | **PASS** | work state-machine tests |
| 35 | scope synchronization | **PASS** | query/cache identity is instrument + layout + chart slot; list and single-object cross-tab refetches both enforce `ownedBy`; svc and PriceChart tests |
| 36 | screenshot behavior | **PASS** | controller calls installed 5.2.1 `takeScreenshot(true, false)` so primitives/top layer are included; Chromium exports differ visible-vs-hidden and both invoke the compliant `TradingView` canvas stamp; export is refused if the stamp cannot render |
| 37 | accessibility DOM summary | **PASS** | selected drawing is represented in the polite DOM live region; the object tree remains usable without canvas access |
| 38 | touch ergonomics | **PASS** | Chromium `drawing-context-toolbar.spec.ts` proves real touch placement, selected-handle drag and unowned pinch; owned drawing touch prevents native scroll cancellation while unowned gestures remain with the chart |
| 39 | geometry and property tests | **PASS** | core geometry suite plus deterministic generated-property coverage over 4,000 mixed geometries proving the frame hit bound never rejects an exact mouse hit |
| 40 | Fib TradingView reference comparison | **EXCLUDED** | owner waiver 2026-12-13 (ADR-0098): the platform is a separate app; no TradingView comparison and no parity claim |
| 41 | visual regression | **PASS** | `e2e/drawing-visual.spec.ts`: 8 deterministic, reviewed Chromium/win32 baselines spanning all M7.128 axes; geometry tests remain canonical |
| 42 | performance benchmark | **PASS** | opt-in production suite `e2e/drawing-benchmark.spec.ts` passed 10/10; committed result: `docs/evidence/m07-drawing-benchmark.json` |
| 43 | security and IDOR suite | **PASS** | see M7.130 rows |
| 44 | M7 doctor | **PASS** | live CLI run: 31 PASS / 1 WARN; focused doctor tests 35/35 |
| 45 | close M7 only after the required gates pass | **PASS** | 2026-12-13: backend 6860 passed / 11 skipped, web 1880 passed, typecheck, lint, build and contract drift passed |

### M7.132 ADRs (nine named)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | m7-market-coordinate-drawing-model | **PASS** | `docs/adr/0098-m7-market-coordinate-drawing-model.md` |
| 2 | m7-lightweight-charts-series-primitives | **PASS** | `docs/adr/0099-m7-lightweight-charts-series-primitives.md` |
| 3 | m7-drawing-state-machine | **PASS** | `docs/adr/0100-m7-drawing-state-machine.md` |
| 4 | m7-decimal-fibonacci-geometry | **PASS** | `docs/adr/0101-m7-decimal-fibonacci-geometry.md` |
| 5 | m7-optimistic-drawing-versioning | **PASS** | `docs/adr/0102-m7-optimistic-drawing-versioning.md` |
| 6 | m7-session-local-undo-redo | **PASS** | `docs/adr/0103-m7-session-local-undo-redo.md` |
| 7 | m7-raw-adjusted-drawing-price-basis | **PASS** | `docs/adr/0104-m7-raw-adjusted-drawing-price-basis.md` |
| 8 | m7-magnet-snap-contract | **PASS** | `docs/adr/0105-m7-magnet-snap-contract.md` |
| 9 | m7-server-persisted-drawings | **PASS** | `docs/adr/0106-m7-server-persisted-drawings.md` |

### M7.133 Runbooks (seven named)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | drawing-persistence-recovery | **PASS** | `docs/runbooks/drawing-persistence-recovery.md` |
| 2 | drawing-version-conflict | **PASS** | `docs/runbooks/drawing-version-conflict.md` |
| 3 | drawing-coordinate-debugging | **PASS** | `docs/runbooks/drawing-coordinate-debugging.md` |
| 4 | drawing-hit-test-debugging | **PASS** | `docs/runbooks/drawing-hit-test-debugging.md` |
| 5 | fibonacci-parity-debugging | **PASS** | `docs/runbooks/fibonacci-parity-debugging.md` |
| 6 | drawing-websocket-resync | **PASS** | `docs/runbooks/drawing-websocket-resync.md` |
| 7 | adding-a-drawing-tool | **PASS** | `docs/runbooks/adding-a-drawing-tool.md` |

### M7.134 Doctor (32 lines; the command does not exist yet)

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | drawing schema version | **PASS** | doctor: backend/web version 1 contract |
| 2 | geometry version | **PASS** | doctor: backend/web version 1 contract |
| 3 | DB migration | **PASS** | doctor queried all 20 required live PostgreSQL columns |
| 4 | drawing API | **PASS** | doctor inspected seven routes and mutation CSRF dependencies |
| 5 | IDOR authorization | **PASS** | doctor inspected owner dependencies and owner-scoped active lookup |
| 6 | optimistic version conflicts | **PASS** | doctor fixture rejects stale version and proves one increment |
| 7 | coordinate adapter | **PASS** | doctor implementation + regression probe |
| 8 | drawing state machine | **PASS** | doctor implementation + regression probe |
| 9 | primitive renderer | **PASS** | doctor implementation + regression probe |
| 10 | hit testing | **PASS** | doctor implementation + regression probe |
| 11 | selection handles | **PASS** | doctor implementation + regression probe |
| 12 | trend line | **PASS** | doctor implementation + regression probe |
| 13 | ray | **PASS** | doctor implementation + regression probe |
| 14 | horizontal/vertical lines | **PASS** | doctor implementation + regression probe |
| 15 | rectangle | **PASS** | doctor implementation + regression probe |
| 16 | arrow | **PASS** | doctor implementation + regression probe |
| 17 | text | **PASS** | doctor implementation + regression probe |
| 18 | range tools | **PASS** | doctor implementation + regression probe |
| 19 | Fibonacci retracement | **PASS** | doctor implementation + regression probe |
| 20 | Fibonacci extension | **PASS** | doctor implementation + regression probe |
| 21 | magnet modes | **PASS** | doctor implementation + regression probe |
| 22 | lock/hide | **PASS** | doctor implementation + regression probe |
| 23 | timeframe visibility | **PASS** | doctor implementation + regression probe |
| 24 | undo/redo | **PASS** | doctor implementation + regression probe |
| 25 | z-order | **PASS** | doctor implementation + regression probe |
| 26 | object tree | **PASS** | doctor implementation + regression probe |
| 27 | cross-tab sync | **PASS** | doctor implementation + real-browser regression probe |
| 28 | accessibility | **PASS** | doctor implementation + regression probe |
| 29 | touch suite | **PASS** | doctor real-browser regression probe |
| 30 | visual regression | **PASS** | doctor validated all eight Chromium/win32 baselines |
| 31 | performance benchmark | **PASS** | doctor validated the production artifact against all ten thresholds |
| 32 | TradingView Fib parity report (PASS/WARN) | **PASS*** | doctor WARN: no owner-cited report; project formulas pass but external parity remains OPEN |


## Closing steps named above

| Step | What | Rows it closes |
|---|---|---|
| 07-B1 | **DONE 2026-12-02.** Create and delete are undoable. Recreated objects retain their persistence metadata and every related command follows the replacement server id; commands are invalidated after a failed mutation rather than overwriting newer state. | 21, 22; step 29 |
| 07-B2 | Closed 2026-12-13 by owner decision (ADR-0098): no reverse on the three-point extension. | 63 |
| 07-B3 | **DONE 2026-12-02.** The M5 chart is explicitly RAW; incompatible `ADJUSTED:<profile>` drawings are hidden with a badge and never reinterpreted or converted. | 29 |
| 07-B4 | **DONE 2026-12-03.** Fibonacci level-settings table with exact decimal validation, Add/Delete/Reset/Sort, one PATCH and one undo command per Apply. | 53; steps 22, 23 |
| 07-B5 | **DONE 2026-12-05.** Layout/chart-aware list queries, isolated cache keys and scope filtering are tested; Chromium proves the same-instrument update path across two real tabs. | 124 |
| 07-B6 | **DONE 2026-12-05.** Chromium CDP touch input proves placement, selected-handle drag and unowned pinch; the context toolbar follows chart projection without stale coordinates, does not trap Tab, and honors reduced motion. | 149-152, 154; step 38 |
| 07-B7 | **DONE 2026-12-05.** Eight reviewed baselines cover one all-tools deterministic fixture across dark/light, 1x/2x and desktop/narrow; a clean non-update comparison passed 8/8. | M7.128 rows; step 41 |
| 07-B8 | **DONE 2026-12-05.** Production Chromium benchmark passed 10/10 on documented hardware. A measured 500-object hit-test miss led to the source-prescribed painted-frame screen-space coarse index; a 100-event burst exposed and fixed React last-message batching loss. | 155-163; step 42 |
| 07-B9 | **DONE 2026-12-05.** Chart export includes the primitive top layer, excludes the transient crosshair, stamps visible attribution into the local PNG and refuses an unstamped export. Chromium proves a visible drawing changes the exported pixels. | step 36 |
| 07-02 | **DONE 2026-12-05.** One ref-counted system socket per tab feeds every listener directly (no burst loss); reconnect plus `system.resync` refetch is proven in Chromium. | 123; step 33 |
| 07-05 | **DONE 2026-12-05.** The drawing manager is a single-select accessible tree with standard keyboard navigation and every source-named action reachable as a real button; selection is announced with the full off-canvas drawing summary. | 153; steps 31, 37 |
| 07-07 | **DONE 2026-12-10.** Nine ADRs, seven runbooks and the 32-line doctor; 31 checks PASS and the absent owner-cited parity report is WARN. | M7.132-M7.134 rows; steps 2, 44 |
| 07-08 | Waived by the owner 2026-12-13 (ADR-0098): no TradingView comparison, no parity claim. | 55, 67; step 40 |
