# M5 gate: Definition of Done (M5.238) and acceptance inventory (M5.239)

Source: `spec/milestones/M05.md` M5.238 (checklist) and M5.239 (minimum acceptance tests). Written by the
foundation closeout (`docs/prompts/foundation-closeout.md`, item 05-01) on 2026-11-03.

Legend: **PASS** = a named test or command was run and passed; **PASS\*** = run, with the caveat in the
evidence column (usually: the logic is tested but the page does not use it yet, or the library was
mocked); **OPEN** = not built or not verified, the closing step is named (05-Bxx, below); **OWNER** = only
a person can do it. A row is never PASS because code "looks right".

Environment: Windows 11, Chromium through Playwright, `lightweight-charts` 5.2.1. Nothing is committed and
CI has run none of this.

| Part | Rows | PASS | PASS* | OPEN | OWNER | EXCLUDED |
|---|---|---|---|---|---|---|
| M5.238 Definition of Done checklist | 73 | 69 | 3 | 0 | 1 | 0 |
| M5.239 acceptance inventory | 195 | 190 | 4 | 0 | 1 | 0 |

**Closeout status (2026-11-06).** Every row that was OPEN is closed with a named test or command: the
page now has the scale modes, volume toggle, session control, time-zone labels, route and stored
choices, the OHLCV legend, source/freshness/lifecycle badges and banners, live bars through the app's own
socket (with catch-up after a reconnect and Go to latest), the keyboard and screen-reader layer, the
reference line, touch behaviour, theme switching without a rebuild, an image export, chart baselines and
the benchmark. What is left is marked PASS\* with its reason: Firefox cannot start on this host (a
Windows runtime problem, OWNER-ACTIONS 10), the Treasury instruments have no series the API links to
them, one 79 ms task in the sidebar benchmark has not been traced, a gap in the data is stated by a
banner but not drawn as blank space (the library places bars by position), the library's own shift on
a new bar has no pixel test, and the manual screen-reader pass is an owner task (OWNER-ACTIONS 6).

Rows counted by script from the tables below; the DoD part is 8 sections.

## M5.238 Definition of Done checklist

### Library/compliance

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | `lightweight-charts@5.2.1` pinned | **PASS** | chart-compliance.test.ts 'is pinned to exactly 5.2.1' and 'the lockfile resolves that one version' (break-checked: `^5.2.1` fails it) |
| 2 | local installed typings inspected | **PASS** | `npx tsc -b` compiles every chart file against the installed 5.2.1 typings; the attribution option was read in `dist/typings.d.ts:3165-3176` |
| 3 | v5 API only | **PASS** | chart-compliance.test.ts 'builds every series with the v5 addSeries' and 'no source uses the removed v4 series factories' (break-checked) |
| 4 | TradingView attribution logo remains enabled | **PASS** | lwc-controller.test.ts 'keeps the TradingView attribution logo switched on' and chart-compliance.test.ts (break-checked: `false` fails both). Seen on screen: see ACC 176 |
| 5 | NOTICE/license provenance retained | **PASS** | `NOTICE` at the repository root; chart-compliance.test.ts 'carries the Lightweight Charts attribution'; ADR-0068 |
| 6 | no CDN/master dependency | **PASS** | chart-compliance.test.ts 'nothing loads the library or any script from a CDN or a master build' |

### Engine

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 7 | one chart instance per workspace | **PASS** | price-chart.test.tsx 'an instrument switch keeps the one chart' and 'a timeframe button reloads ... same canvas' |
| 8 | chart lifecycle cleanup reliable | **PASS** | price-chart.test.tsx 'a remount creates one chart, and fifty mount/unmount cycles leave none behind' (break-checked: removing `controller.dispose()` fails it) |
| 9 | Strict Mode produces no duplicate chart/listeners | **PASS** | price-chart.test.tsx 'Strict Mode leaves exactly one live chart and the same listeners as a normal mount' (break-checked); `main.tsx` mounts in StrictMode, so every Playwright chart test already runs under it |
| 10 | chart controller isolates library | **PASS** | chart-compliance.test.ts 'only the controller and the drawings primitive import the library (M5.238 engine isolation)' (break-checked: a third importer fails it) |
| 11 | price and volume panes work | **PASS** | lwc-controller.test.ts 'draws candles and a separate volume histogram on their own scale' (mocked library); instruments.spec.ts 'a backfilled crypto instrument draws real candles' (real library, canvas with drawn pixels); e2e/chart-visual.spec.ts baselines show candles and the volume strip |
| 12 | future pane registry supports indicators | **PASS** | chart-indicators.test.ts 'puts an overlay on the price pane and an oscillator in its own pane'; lwc-controller.test.ts 'setIndicators creates a series per plot, on its own pane' |
| 13 | theme changes use applyOptions, not remount | **PASS** | lwc-controller.view.test.ts 'theme (05-B18)' (applyColors restyles the same chart, recolours palette indicator lines, leaves the scale alone); price-chart.test.tsx 'PriceChart theme change (05-B18)' (no new chart, scale and view kept); hooks/use-theme-change.test.tsx |
| 14 | autoSize handles container resize | **PASS** | lwc-controller.test.ts asserts `autoSize: true`; e2e/chart.spec.ts 'the canvas follows its container when the window is resized, and the observer is released' (real library, Chromium and WebKit) |

### Data

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 15 | M4 is sole market-data source | **PASS** | chart-bars-fetcher.test.ts 'sends no provider, feed or URL: only instrument, timeframe, range and session'; no-web-storage.test.ts 'no frontend code calls a market-data or model provider directly (M2.82)' |
| 16 | canonical M4 bar IDs/lineage remain available | **PASS** | chart-bar-store.test.ts lineage tests; chart-time.test.ts 'resolves a chart coordinate back to canonical identity and revision (M5.30)' |
| 17 | nanoseconds convert correctly to chart seconds | **PASS** | chart-time.test.ts 'converts nanoseconds to Unix SECONDS, not milliseconds (M5.24)'; bar-to-lwc.test.ts |
| 18 | exact decimal strings retained for legend | **PASS** | bar-to-lwc.test.ts (exact strings kept); chart-legend.test.ts 'keeps every digit M4 sent that carries value, and invents none' and 'drops only the zeros M4 pads a price with'; ohlcv-legend.test.tsx; the legend is on the page (PriceChart price legend) |
| 19 | no duplicate chart times | **PASS** | chart-time.test.ts 'refuses two different bars on the same coordinate' |
| 20 | raw/adjustment semantics not lost | **PASS** | market-data.service.test.ts 'asks for the stored series as it is: no adjustment parameter, no selector' (M5.228: the chart shows RAW, the server serves RAW (query_service.py), the selector is hidden until adjusted series are exposed by the API) |
| 21 | gaps remain visible as gaps | **PASS*** | chart-status.test.ts 'never covers a usable chart: older backfill and gaps are non-blocking banners'; price-chart.test.tsx 'an overnight closure is not reported as a gap, a real missing interval is'. The library places bars by position, so a missing interval is not drawn as blank space; the gap is stated by the banner 'Data gap: N missing intervals' and the legend and summary say the same (e2e/chart-visual.spec.ts 'a gap in the data is said ...') |
| 22 | source quality visible | **PASS** | price-chart.test.tsx 'PriceChart source, freshness and status (05-B5)' 'names the source the server chose and what it can and cannot be trusted for' (badge with the detail on hover) |
| 23 | BIST/yfinance labeled unofficial/delayed | **PASS** | chart-badges.test.ts 'names the source precisely and says what its data is'; e2e/chart-visual.spec.ts 'delayed, unofficial Borsa Istanbul data is never dressed as live' (baseline chart-delayed-bist) |
| 24 | references use line series | **PASS** | reference-chart.test.tsx 'draws a line of one value per date: no candles, no volume, no session, no timeframe, no live badge'; instrument-page.test.tsx 'which chart an instrument gets (05-B9)'; e2e/chart-visual.spec.ts 'a reference series is a line ...' |

### History

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 25 | initial history loads reasonable window | **PASS** | chart-bars-fetcher.test.ts 'asks for the per-timeframe default window ending at the next whole bar' |
| 26 | initial visible range does not fit all years | **PASS** | lwc-controller.view.test.ts 'initial frame (05-B15)' and 'the frame follows the size until the chart is touched'; price-chart.test.tsx 'frames the latest bars once per identity, not on every update' |
| 27 | scroll-left prefetch uses logical-range API | **PASS** | lwc-controller.test.ts 'reports the visible range with canonical nanoseconds and bar counts' (subscribeVisibleLogicalRangeChange); price-chart.test.tsx range listener tests |
| 28 | pending requests dedupe | **PASS** | chart-history-loader.test.ts 'never starts a second request while one is pending'; chart-session.test.ts 'does not start a second request while one is pending (request storm)' |
| 29 | history prepend preserves viewport | **PASS** | chart-session.test.ts 'prepends 1000 older bars once and restores the same visible range' |
| 30 | exhausted history stops requesting | **PASS** | chart-session.test.ts 'stops asking once coverage says the beginning was reached' |
| 31 | source limitation is shown | **PASS** | chart-badges.test.ts 'a source that keeps 60 days of intraday history cannot fill the longer intraday windows'; price-chart.test.tsx 'PriceChart source, freshness and status (05-B5)' 'disables the timeframes the source cannot fill and says why, without trying them' |
| 32 | stale query responses cannot overwrite current chart | **PASS** | chart-session.test.ts 'a late 1m response never overwrites the 15m the user chose last', 'AAPL -> NVDA ...', 'ignores an older page that arrives after an instrument switch' |

### Live

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 33 | one M4 browser WS client | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'asks the shared socket for this instrument once and lets go on unmount' (the chart uses api/use-market-socket.ts, the one browser socket of M4.130; market-socket.test.ts) |
| 34 | chart subscription refcounted | **PASS** | market-socket.test.ts 'shares ONE underlying subscription between components (reference count)'; price-chart.test.tsx 'PriceChart live bars (05-B7)' 'moves the subscription with the instrument, never holding two' |
| 35 | latest bar updates use `update()` | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'draws a new live bar, with its volume, from the socket event' and 'applies a higher revision of the same bar and ignores a repeat or an older one'; chart-session.test.ts |
| 36 | old revisions ignored | **PASS** | chart-session.test.ts 'applies revisions 1, 3, 2 in that order and ends on 3'; chart-bar-store.test.ts |
| 37 | higher revisions applied | **PASS** | chart-session.test.ts 'applies revisions 1, 3, 2 ...' |
| 38 | older revisions use historical update/reload path | **PASS** | chart-session.test.ts 'an older known bar goes through the historical update path', 'asks for a reload instead of guessing when an older bar is unknown' |
| 39 | candle + volume update atomically | **PASS** | chart-session.test.ts 'rejects a bar it cannot draw faithfully and changes nothing (M5.154)' |
| 40 | historical user viewport is never forcibly pulled right | **PASS** | chart-session.test.ts 'never pulls a user who panned away back to now' |
| 41 | Go to latest works | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'offers Go to latest only while looking at history, and it returns to the newest bar'; chart-session.test.ts 'never pulls a user who panned away back to now; Go to latest returns to the edge' |
| 42 | source reconnect does not blank history | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'a reconnect keeps the history on screen and then folds in the latest, once'; chart-session.test.ts 'catch-up after the socket reconnects (M5.159, ACC 83)' |

### UX

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 43 | 1m/5m/15m/30m/1h/4h/1D selector | **PASS** | price-chart.test.tsx 'every timeframe is a real button in an accessible group' and 'a timeframe button reloads with that timeframe' |
| 44 | unsupported timeframes disabled/explained | **PASS** | price-chart.test.tsx 'PriceChart source, freshness and status (05-B5)' 'disables the timeframes the source cannot fill and says why, without trying them' |
| 45 | Price/Log/%/Indexed scale modes | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'offers the four scale modes and applies the one chosen, remembering it'; lwc-controller.view.test.ts 'scale mode (M5.96-M5.102)'; e2e/chart.spec.ts 'chart choices in the address survive a reload and Back' |
| 46 | session control appropriate to market | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'lets an equity choose regular or extended hours and asks the server for the choice' and 'shows crypto as 24/7 with nothing to choose, and asks for the continuous session'; chart-controls-model.test.ts |
| 47 | crosshair | **PASS** | lwc-controller.test.ts 'reports the bar under the crosshair only while the pointer is over the chart'; Playwright `instruments.spec.ts` moves the pointer over the chart |
| 48 | OHLCV legend | **PASS** | ohlcv-legend.test.tsx; chart-legend.test.ts; price-chart.test.tsx 'PriceChart price legend (05-B4)'; e2e/chart-visual.spec.ts 'the crosshair on one bar, with its values in the legend' |
| 49 | source/freshness badge | **PASS** | price-chart.test.tsx 'PriceChart source, freshness and status (05-B5)' 'shows the freshness the server reports and its reason, and none before it answers'; chart-badges.test.ts 'freshness chip'; market-data.service.test.ts 'freshness of the newest value (05-B5)' |
| 50 | lifecycle badge for inactive instrument | **PASS** | price-chart.test.tsx 'PriceChart source, freshness and status (05-B5)' 'says in words that the instrument is not active, over a chart that still draws'; e2e/chart.spec.ts 'an instrument that is not active still loads its history, and asks for no live stream' |
| 51 | compact mobile toolbar | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'uses the phone frame and folds the options when the screen is narrow'; e2e/chart.spec.ts 'touch (05-B10)' 'the chart fits the screen and its options stay reachable'; e2e/chart-visual.spec.ts 'the chart and its folded options fit a phone' |
| 52 | volume can be hidden | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'hides and shows volume, and remembers the choice'; lwc-controller.view.test.ts 'volume (05-B2)' |
| 53 | source errors truthful | **PASS** | price-chart.test.tsx 'shows an error state without inventing data when the request fails' and 'says so plainly when the server has no data' |
| 54 | no fake values | **PASS** | price-chart.test.tsx 'says so plainly when the server has no data, instead of drawing anything'; chart-indicators.test.ts 'warm-up draws nothing as zero' |

### Accessibility

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 55 | chart region keyboard-focusable | **PASS** | price-chart.test.tsx 'PriceChart accessibility layer (05-B8)' 'is a focusable region named for the instrument and the timeframe'; e2e/chart.spec.ts 'keyboard (05-B8)' (real library) |
| 56 | chart name/description available to assistive technology | **PASS** | price-chart.test.tsx 'loads the daily chart' finds `group` named 'Price chart for AAPL, 1D candles'; axe scan of the instrument page clean (accessibility.spec.ts) |
| 57 | keyboard data-point navigation | **PASS** | use-chart-keyboard.test.tsx 'Left from nothing reads the bar before the newest, and keeps moving', 'Page keys jump ten bars, Home and End go to the ends'; e2e/chart.spec.ts 'arrow keys read bars aloud, plus and minus zoom, and Tab leaves the chart' |
| 58 | keyboard zoom/pan | **PASS** | use-chart-keyboard.test.tsx 'plus and minus zoom, and say so'; lwc-controller.view.test.ts 'keyboard support (05-B8)'; e2e/chart.spec.ts (zoom in and out in a real browser) |
| 59 | chart can be exited with Tab | **PASS** | e2e/chart.spec.ts 'arrow keys read bars aloud, plus and minus zoom, and Tab leaves the chart' (Chromium and WebKit); use-chart-keyboard.test.tsx 'never takes Tab, so the region can always be left' |
| 60 | no keyboard trap | **PASS** | e2e/chart.spec.ts 'keyboard (05-B8)': Tab leaves the chart (at most one extra stop, the library's attribution link) and Shift+Tab returns; price-chart.test.tsx 'PriceChart accessibility layer (05-B8)' 'does not trap the keyboard: Tab leaves the chart region' |
| 61 | focus visible | **PASS** | price-chart.test.tsx 'PriceChart accessibility layer (05-B8)' 'has a visible focus ring'; e2e/chart.spec.ts (the computed outline of the focused region is not 'none') |
| 62 | streaming values do not flood aria-live | **PASS** | price-chart.test.tsx 'PriceChart accessibility layer (05-B8)' 'a live bar changes nothing that is spoken'; chart-accessibility.test.ts 'does not read streaming updates by default' |
| 63 | reduced-motion behavior considered | **PASS** | price-chart.test.tsx 'PriceChart accessibility layer (05-B8)' 'turns touch inertia off when the person asks for less motion' and 'keeps touch inertia when motion is not reduced'; lwc-controller.view.test.ts 'turns touch inertia off for people who ask for less motion, and back on' (the library animates nothing else; scrollToRealTime is immediate) |
| 64 | manual screen-reader test | **OWNER** | OWNER-ACTIONS row 6 (a person with NVDA/VoiceOver) |

### Testing

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 65 | unit tests | **PASS** | the web unit suite; counts are recorded in M05.md under 'Closeout run' |
| 66 | browser integration | **PASS** | Playwright `instruments.spec.ts`, `events.spec.ts` against the real API and database |
| 67 | visual snapshots | **PASS** | e2e/chart-visual.spec.ts (10 baselines in e2e/chart-visual.spec.ts-snapshots, Chromium win32, seven consecutive identical runs) |
| 68 | race tests | **PASS** | chart-session.test.ts 'races' group; chart-follow.test.ts RequestGuard |
| 69 | DST tests | **PASS** | chart-time.test.ts 'shows the correct New York time across the DST changes' and 'the fall-back hour is two DIFFERENT coordinates' |
| 70 | source-quality tests | **PASS** | chart-status.test.ts; chart-badges.test.ts; price-chart.test.tsx 'PriceChart source, freshness and status (05-B5)' |
| 71 | cross-browser critical tests | **PASS*** | WebKit 26.6: the chart-critical tests pass (CROSS_BROWSER=1: 'search finds a seeded instrument', 'backfilled crypto instrument draws real candles', 'arrow keys read bars aloud', 'canvas follows its container', 'browser Back returns to the previous instrument'). Firefox cannot start on this host (side-by-side configuration of the Visual C++ runtime, reinstall of the Playwright build did not help; OWNER-ACTIONS 10) |
| 72 | performance benchmark | **PASS** | e2e/chart-benchmark.spec.ts (docs/evidence/m05-chart-benchmark.json): 10 tests in the production build (2k/10k/20k initial, 1k prepend, live 1/s and 10/s, crosshair p95, sidebar, 50 mount/unmount); numbers and the machine are in the json |
| 73 | accessibility manual/automated checks | **PASS*** | automated: accessibility.spec.ts (axe on every route); manual: OWNER row 6 |
## M5.239 acceptance inventory

### Version/compliance

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 1 | package version exactly 5.2.1 | **PASS** | chart-compliance.test.ts 'is pinned to exactly 5.2.1' |
| 2 | chart factory uses v5 `addSeries` | **PASS** | chart-compliance.test.ts 'builds every series with the v5 addSeries' |
| 3 | no `addCandlestickSeries` in M5 source | **PASS** | chart-compliance.test.ts 'no source uses the removed v4 series factories' |
| 4 | attribution logo enabled | **PASS** | lwc-controller.test.ts 'keeps the TradingView attribution logo switched on' |
| 5 | project notices include the attribution source | **PASS** | chart-compliance.test.ts 'the repository NOTICE carries the Lightweight Charts attribution' |
| 6 | no CDN runtime import | **PASS** | chart-compliance.test.ts 'nothing loads the library or any script from a CDN or a master build' |
| 7 | no master/preview package dependency | **PASS** | chart-compliance.test.ts same test (no git/URL/range specifiers) and the lockfile test |

### Time/data conversion

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 8 | epoch ns -> exact integer seconds for a 1m bar | **PASS** | chart-time.test.ts 'converts nanoseconds to Unix SECONDS, not milliseconds (M5.24)' |
| 9 | JavaScript milliseconds cannot pass the adapter unnoticed | **PASS** | bar-to-lwc.test.ts 'refuses a millisecond-sized timestamp and a JavaScript number as nanoseconds (M5.239 item 9)' (break-checked) |
| 10 | daily BusinessDay conversion correct | **PASS*** | chart-time.test.ts 'formats a date and a business day in the given zone' (helper). Daily bars are drawn at their UTC-second coordinate (decision recorded in M05.md, chart-time row); ADR-0068 states it |
| 11 | canonical start preserved in lookup | **PASS** | chart-time.test.ts 'resolves a chart coordinate back to canonical identity and revision (M5.30)' |
| 12 | original decimal OHLC preserved | **PASS** | bar-to-lwc.test.ts 'keeps the nanosecond identity exact as a bigint and the decimals as strings'; chart-bars-fetcher.test.ts 'turns market bars into canonical bars with exact strings' |
| 13 | chart number finite | **PASS** | bar-to-lwc.test.ts 'refuses a price the chart could not draw faithfully' |
| 14 | duplicate converted time rejected | **PASS** | chart-time.test.ts 'refuses two different bars on the same coordinate instead of drawing one quietly' |
| 15 | OHLC invariant checked | **PASS** | bar-to-lwc.test.ts 'refuses a bar whose high or low is impossible (M5.239 item 15)' (break-checked; `high < low` is implied by the other two conditions, so it is not tested separately) |
| 16 | source build ID retained | **PASS** | chart-bar-store.test.ts 'a different build id marks the series stale'; `CanonicalChartBar.buildId` |
| 17 | revision retained | **PASS** | chart-time.test.ts 'keeps the newest revision of a bar'; chart-bar-store.test.ts mergeBars |

### Lifecycle

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 18 | create chart once | **PASS** | price-chart.test.tsx 'a timeframe button reloads ... on the same canvas' (created = 1) |
| 19 | destroy chart cleanly | **PASS** | price-chart.test.tsx 'destroys the chart on unmount' |
| 20 | remount creates one chart | **PASS** | price-chart.test.tsx 'a remount creates one chart, and fifty mount/unmount cycles leave none behind' |
| 21 | Strict Mode no duplicate canvas | **PASS** | price-chart.test.tsx 'Strict Mode leaves exactly one live chart ...' |
| 22 | Strict Mode no duplicate listeners | **PASS** | price-chart.test.tsx same test (listener count equals a normal mount; none left after unmount) |
| 23 | time-range listener unsubscribed | **PASS** | lwc-controller.test.ts 'unsubscribes the very range listener it subscribed when it is disposed (M5.239 item 23)' (break-checked) |
| 24 | crosshair listener unsubscribed | **PASS** | lwc-controller.test.ts 'stops reporting once unsubscribed, and unsubscribing after dispose is harmless' |
| 25 | ResizeObserver path clean | **PASS** | e2e/chart.spec.ts 'the canvas follows its container when the window is resized, and the observer is released' (a ResizeObserver wrapper counts what the chart observes and finds it released after leaving the page) |

### Resize

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 26 | window resize | **PASS** | e2e/chart.spec.ts 'the canvas follows its container when the window is resized, and the observer is released' (real library) |
| 27 | sidebar open | **PASS** | e2e/chart.spec.ts 'opening and closing the watchlist drawer resizes the chart and restores it' (real library) |
| 28 | sidebar close | **PASS** | e2e/chart.spec.ts 'opening and closing the watchlist drawer resizes the chart and restores it' (real library) |
| 29 | 1024 responsive switch | **PASS** | e2e/chart.spec.ts 'the 1024 breakpoint switches the shell layout and the chart still fills its container' (real library) |
| 30 | mobile orientation fixture | **PASS** | e2e/chart.spec.ts 'turning a phone sideways and back resizes the canvas both times' (real library) |
| 31 | no horizontal overflow | **PASS** | e2e/chart.spec.ts 'the 1024 breakpoint switches ...' asserts no horizontal page scroll at 1100, 1024, 1023 and 800 wide; 'touch (05-B10)' at 390 wide |
| 32 | canvas fits parent | **PASS** | e2e/chart.spec.ts 'the canvas follows its container ...' (chart root within 1 px of its container at 1440, 1200, 1024 and 900 wide) (real library) |

### Price/volume

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 33 | candlesticks render | **PASS** | lwc-controller.test.ts (mocked library); e2e/chart.spec.ts 'a backfilled crypto instrument draws real candles' (instruments.spec.ts: canvas has drawn pixels); e2e/chart-visual.spec.ts baselines show real candles |
| 34 | volume pane renders | **PASS** | lwc-controller.test.ts 'draws candles and a separate volume histogram on their own scale'; e2e/chart-visual.spec.ts baselines (the volume strip is drawn under the candles) |
| 35 | volume uses the same bar times | **PASS** | lwc-controller.test.ts 'sends canonical UTC SECONDS and converts exact decimals only at this edge' (candle and volume points compared) |
| 36 | null volume hides/omits correctly | **PASS** | bar-to-lwc.test.ts 'a missing volume is a whitespace point, not a zero-height bar' |
| 37 | volume update follows candle revision | **PASS** | lwc-controller.test.ts 'a revision of an older bar is a controlled setData of the whole window' and 'appends and restates the newest bar' |
| 38 | volume can be hidden | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'hides and shows volume, and remembers the choice' |
| 39 | pane resize obeys bounds | **PASS** | lwc-controller.view.test.ts 'the volume strip has bounds (M5.197-M5.198)': a fixed 15-40% share of the pane. No resize control exists (ADR-0068), so there is no height to persist; M5.197 applies only 'if user changes volume pane height'; the indicator panes' stretch factors are tested ('the price pane is kept dominant over indicator panes') |
| 40 | pane ratio survives instrument switch | **PASS** | lwc-controller.test.ts 'keeps the volume strip and price margins when another instrument is loaded (M5.239 item 40)' |

### Timeframes

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 41 | 1m maps 60 | **PASS** | chart-timeframes.test.ts 'maps every timeframe to the seconds M4 uses and back' |
| 42 | 5m maps 300 | **PASS** | same test |
| 43 | 15m maps 900 | **PASS** | same test; price-chart.test.tsx 'a timeframe button reloads' sends 900 |
| 44 | 30m maps 1800 | **PASS** | same test |
| 45 | 1h maps 3600 | **PASS** | same test |
| 46 | 4h maps 14400 | **PASS** | same test |
| 47 | 1D maps daily policy | **PASS** | same test; price-chart.test.tsx 'loads the daily chart' sends 86400 |
| 48 | unsupported timeframe disabled | **PASS** | price-chart.test.tsx 'PriceChart source, freshness and status (05-B5)' 'disables the timeframes the source cannot fill and says why, without trying them' |
| 49 | route timeframe validated | **PASS** | instrument-page.test.tsx 'chart route state (05-B3, 05-B17)' 'hands the chart its market and the route it was opened with'; e2e/chart.spec.ts 'chart choices in the address survive a reload and Back' |
| 50 | invalid timeframe safe fallback | **PASS** | instrument-page.test.tsx 'ignores values it does not know instead of passing them on'; chart-state.test.ts 'ignores unknown or malformed values' |

### Initial load

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 51 | loading state contains no fake candles | **PASS** | price-chart.test.tsx 'says so plainly when the server has no data'; chart-status.test.ts skeleton case |
| 52 | initial request correct instrument | **PASS** | price-chart.test.tsx 'loads the daily chart' (instrumentId in the request) |
| 53 | initial request correct session | **PASS** | price-chart.test.tsx same (sessionPolicy REGULAR_ONLY) |
| 54 | initial request correct adjustment | **PASS** | market-data.service.test.ts 'asks for the stored series as it is: no adjustment parameter, no selector' (RAW only; M5.228 hides the selector) |
| 55 | latest 100-150-ish bar viewport set by configuration | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'frames the latest bars once per identity, not on every update' (120 bars on a desktop, 80 on a phone) |
| 56 | does not fit five years automatically | **PASS** | lwc-controller.view.test.ts 'initial frame (05-B15)' 'shows the latest bars filling the width minus the right margin': 300 loaded bars show 120, not all |

### Infinite history

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 57 | logical-range listener fires history prefetch | **PASS** | price-chart.test.tsx range-listener tests; chart-session.test.ts 'prepends 1000 older bars once ...' |
| 58 | bars-before threshold works | **PASS** | chart-history-loader.test.ts 'requests only when the bars before the viewport fall under the threshold', 'is half the visible bars, bounded to 100-500' |
| 59 | pending request suppresses duplicate | **PASS** | chart-history-loader.test.ts 'never starts a second request while one is pending' |
| 60 | older request uses earliest canonical bar | **PASS** | chart-history-loader.test.ts 'asks for a window that ends at the earliest canonical bar' |
| 61 | prepend merges sort order | **PASS** | chart-bar-store.test.ts 'merges older bars once and reports how many were new' |
| 62 | duplicate old/new boundary deduped | **PASS** | chart-bar-store.test.ts 'a duplicate older page changes nothing'; mergeBars dedupe |
| 63 | higher revision wins merge | **PASS** | chart-bar-store.test.ts 'sorts, dedupes by start and keeps the highest revision whatever the arrival order' |
| 64 | source/build mismatch rejected | **PASS** | chart-bar-store.test.ts 'a different build id marks the series stale so it is reloaded, not merged' |
| 65 | viewport preserved within tolerance | **PASS** | chart-session.test.ts 'prepends 1000 older bars once and restores the same visible range' |
| 66 | exhausted prevents loop | **PASS** | chart-session.test.ts 'stops asking once coverage says the beginning was reached' |
| 67 | retryable failure permits retry | **PASS** | chart-session.test.ts 'retries a failed history request only after the cooldown' |
| 68 | source-blocked state is distinct | **PASS** | chart-history-loader.test.ts 'a source that cannot serve older data blocks further automatic requests' |

### Live

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 69 | M4 WS used, not provider direct | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)': every subscription goes through api/use-market-socket.ts (our own WebSocket); chart-compliance.test.ts: the chart folder imports no provider client |
| 70 | one browser socket | **PASS** | api/market-socket.ts is one per app (market-socket.test.ts); the chart subscribes through it (use-market-socket.ts) |
| 71 | chart acquires subscription | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'asks the shared socket for this instrument once and lets go on unmount' |
| 72 | chart releases subscription | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'asks the shared socket ...' (released on unmount) and 'moves the subscription with the instrument, never holding two' |
| 73 | shared watchlist ref remains | **PASS** | market-socket.test.ts 'shares ONE underlying subscription between components (reference count)': releasing one listener sends no unsubscribe while another holds it; the chart releases only its own |
| 74 | current same-time bar `update()` | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'applies a higher revision of the same bar and ignores a repeat or an older one' (the same-time bar is updated, not appended); chart-session.test.ts |
| 75 | new later-time bar appends | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'draws a new live bar, with its volume, from the socket event'; chart-session.test.ts 'appends a new bar and updates the last one' |
| 76 | older valid revision handled | **PASS** | chart-session.test.ts 'an older known bar goes through the historical update path' |
| 77 | stale revision ignored | **PASS** | chart-bar-store.test.ts 'updates the last bar on a newer revision and ignores an old or equal one (M5.72)' |
| 78 | revision 1->3->2 ends at 3 | **PASS** | chart-session.test.ts 'applies revisions 1, 3, 2 in that order and ends on 3 (M5.194)' |
| 79 | candle/volume atomic | **PASS** | chart-session.test.ts 'rejects a bar it cannot draw faithfully and changes nothing (M5.154)' |
| 80 | new live bar follows at the right edge | **PASS*** | chart-follow.test.ts 'a new bar may shift the viewport only while following' (the rule); the library's own shiftVisibleRangeOnNewBar does the shift. No pixel test of the shift itself |
| 81 | new live bar does not follow when historical | **PASS** | chart-session.test.ts 'never pulls a user who panned away back to now' |
| 82 | Go to latest restores follow mode | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'offers Go to latest only while looking at history, and it returns to the newest bar'; chart-session.test.ts |
| 83 | reconnect does not erase history | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'a reconnect keeps the history on screen and then folds in the latest, once' (setData is not called again); chart-session.test.ts 'catch-up ... folds the canonical latest bars in without replacing or erasing what is held' |
| 84 | source offline leaves chart visible | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'tells the person when the server refused the subscription; history stays' and 'a reconnect keeps the history on screen ...'; chart-state.test.ts |
| 85 | source stale badge updates | **PASS** | price-chart.test.tsx 'PriceChart source, freshness and status (05-B5)' 'shows the freshness the server reports and its reason, and none before it answers' (the badge follows the server, re-asked every 30 s) |

### Instrument races

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 86 | slow AAPL response cannot overwrite NVDA | **PASS** | chart-session.test.ts 'AAPL -> NVDA: data, identity and live events all agree on NVDA' |
| 87 | AAPL WS event after switch ignored/released | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'ignores another instrument, a quote, a malformed bar, ...'; chart-live.test.ts 'another instrument never enters the chart'; chart-session.test.ts |
| 88 | browser Back restores AAPL | **PASS** | e2e/chart.spec.ts 'browser Back returns to the previous instrument and its chart' (Chromium and WebKit) |
| 89 | inactive instrument loads history | **PASS** | e2e/chart.spec.ts 'an instrument that is not active still loads its history, and asks for no live stream'; chart-status.test.ts |
| 90 | inactive instrument does not demand live stream | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'does not ask for live data for an instrument that is not active, but still loads history'; e2e/chart.spec.ts (no subscribe frame for it on the market socket) |
| 91 | title and data instrument always match | **PASS** | chart-session.test.ts 'AAPL -> NVDA ...'; price-chart.test.tsx 'an instrument switch keeps the one chart' |

### Timeframe races

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 92 | slow 1m cannot overwrite 15m | **PASS** | chart-session.test.ts 'a late 1m response never overwrites the 15m the user chose last' |
| 93 | old live 1m update cannot enter the 15m series | **PASS** | price-chart.test.tsx 'PriceChart live bars (05-B7)' 'a 1m event never enters a 15m chart (ACC 93)' and 'switching the timeframe after an event keeps the old minute out of the new series'; chart-live.test.ts 'a 1m update cannot enter a 15m series' |
| 94 | timeframe switch keeps one chart instance | **PASS** | price-chart.test.tsx 'a timeframe button reloads with that timeframe on the same canvas' |
| 95 | appropriate viewport restored | **PASS** | e2e/chart.spec.ts 'chart choices in the address survive a reload and Back'; chart-state.test.ts 'restores AAPL after visiting NVDA, per timeframe and session' |
| 96 | old request aborted | **PASS** | chart-session.test.ts 'an aborted request that fails is not reported as an error'; 'destroy aborts what is in flight' |

### Scale

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 97 | Normal mode | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'offers the four scale modes and applies the one chosen, remembering it' (Price is the library's normal mode); lwc-controller.view.test.ts 'scale mode' |
| 98 | Log mode | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'offers the four scale modes and applies the one chosen, remembering it' |
| 99 | Percentage mode | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'offers the four scale modes ...' (the % button maps to the library's percentage mode, lwc-controller.view.test.ts) |
| 100 | IndexedTo100 mode | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'offers the four scale modes ...' (Indexed maps to IndexedTo100, lwc-controller.view.test.ts) |
| 101 | non-positive log rejected/disabled | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'disables the log scale, with its reason, when a price is not above zero' and 'falls back to the price scale when the chosen mode stops making sense' |
| 102 | scale preference persists | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'starts from the route, then from the stored choice'; chart-state.test.ts 'saves and loads under the spec key' |
| 103 | theme switch preserves scale | **PASS** | price-chart.test.tsx 'PriceChart theme change (05-B18)' 'restyles the same chart: no new chart, the scale mode and the view stay' |
| 104 | double-click/reset behavior tested | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'resets the view from the button and from a double click on the chart'; lwc-controller.view.test.ts 'resets the view like a double click' |

### Crosshair/legend

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 105 | crosshair event over a known bar | **PASS** | lwc-controller.test.ts 'reports the bar under the crosshair only while the pointer is over the chart' |
| 106 | undefined time safe | **PASS** | lwc-controller.test.ts 'reports the bar under the crosshair only while ...' (undefined time reported as null) |
| 107 | undefined point safe | **PASS** | price-chart.test.tsx 'PriceChart price legend (05-B4)' 'tolerates a crosshair event with no time and no series data'; ohlcv-legend.test.tsx 'a port that throws is no value, not a crash' |
| 108 | missing seriesData safe | **PASS** | price-chart.test.tsx 'tolerates a crosshair event with no time and no series data' (seriesData undefined); chart-legend.test.ts 'no bar (an undefined point) is dashes' |
| 109 | legend uses exact canonical values | **PASS** | chart-legend.test.ts 'keeps every digit M4 sent that carries value, and invents none', 'does not round a price a float cannot hold' |
| 110 | legend latest fallback | **PASS** | ohlcv-legend.test.tsx 'shows the newest bar, exactly, while the pointer is off the chart'; price-chart.test.tsx 'indicator legend' 'shows the latest value until the pointer is on a bar' |
| 111 | volume formatter | **PASS** | chart-price-format.test.ts formatVolume cases |
| 112 | date/time formatter | **PASS** | chart-time.test.ts 'formats a date and a business day in the given zone' |
| 113 | crosshair handler throttled/coalesced | **PASS** | ohlcv-legend.test.tsx 'a burst of crosshair moves costs one render per frame, and the page around it none'; chart-benchmark: crosshair callback p95 0.1 ms over 400 moves |
| 114 | no whole-page rerender storm | **PASS** | ohlcv-legend.test.tsx 'a burst of crosshair moves costs one render per frame, and the page around it none' (the crosshair state lives in the legend) |

### Timezone

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 115 | UTC canonical coordinate preserved | **PASS** | chart-time.test.ts 'converts nanoseconds to Unix SECONDS'; decision: zone applies to labels only |
| 116 | New York display fixture | **PASS** | chart-time.test.ts 'shows the correct New York time across the DST changes' |
| 117 | Istanbul display fixture | **PASS** | chart-time.test.ts 'shows Istanbul (constant UTC+3) and UTC' |
| 118 | crypto UTC fixture | **PASS** | chart-time.test.ts 'maps venues to their exchange zone; crypto is UTC' |
| 119 | daily date not shifted | **PASS** | chart-time.test.ts 'formats a date and a business day in the given zone' |
| 120 | U.S. spring DST fixture | **PASS** | chart-time.test.ts DST test |
| 121 | U.S. fall DST fixture | **PASS** | chart-time.test.ts 'the fall-back hour is two DIFFERENT coordinates with the same wall-clock label' |
| 122 | no duplicate chart times from the display strategy | **PASS** | chart-time.test.ts same fall-back test |
| 123 | timezone switch does not mutate M4 data | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'changes the time labels only: the zone choice reaches the library as formatters'; lwc-controller.view.test.ts 'display zone (05-B14)' (values stay canonical UTC seconds) |

### Sessions/gaps

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 124 | regular-only omits extended bars by request policy | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'lets an equity choose regular or extended hours ...' (REGULAR_ONLY is the default request) |
| 125 | extended mode requests appropriate data | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'lets an equity choose regular or extended hours and asks the server for the choice' (the request carries session_policy EXTENDED) |
| 126 | crypto fixed 24/7 | **PASS** | price-chart.test.tsx 'PriceChart view controls' 'shows crypto as 24/7 with nothing to choose, and asks for the continuous session' and 'ignores a stored extended choice on a market that does not offer one' |
| 127 | expected overnight closure not flagged as a data gap | **PASS** | chart-badges.test.ts 'an overnight or weekend closure and "nothing traded" are not data gaps'; price-chart.test.tsx 'PriceChart source, freshness and status (05-B5)' 'an overnight closure is not reported as a gap, a real missing interval is' |
| 128 | unresolved source gap displayed | **PASS** | price-chart.test.tsx 'PriceChart source, freshness and status (05-B5)' 'an overnight closure is not reported as a gap, a real missing interval is'; e2e/chart-visual.spec.ts 'a gap in the data is said ...' |
| 129 | missing bar not filled | **PASS** | chart-mode.test.ts 'keeps the observation DATE and leaves unpublished days absent (no zero, no forward fill)'; the candle series is given only real bars |
| 130 | source limitation message | **PASS** | chart-badges.test.ts 'a request that failed outright is a source that does not answer ...'; price-chart.test.tsx 'PriceChart source, freshness and status (05-B5)' 'a failed load offers retry' and 'no source: says so and points to the data sources page' |

### Source truthfulness

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 131 | Alpaca badge says IEX | **PASS** | PriceChart source, freshness and status: 'names the source the server chose ...' (IEX via Alpaca) |
| 132 | IEX detail says limited/non-SIP | **PASS** | PriceChart source, freshness and status: the badge's hover text says 'not consolidated U.S. SIP coverage' (same test) |
| 133 | Coinbase badge live | **PASS** | chart-badges.test.ts 'freshness chip' (LIVE with the source named); chart-visual 'dark theme, live source' |
| 134 | Yahoo BIST says delayed/unofficial | **PASS** | e2e/chart-visual.spec.ts 'delayed, unofficial Borsa Istanbul data is never dressed as live' |
| 135 | ECB says reference | **PASS** | reference-chart.test.tsx 'names the source and says these are dated reference values, not a price' (ECB reference rate) |
| 136 | Treasury says reference | **PASS** | chart-status.test.ts (U.S. Treasury reference rate); a Treasury instrument has no linked series and says so: reference-chart.test.tsx 'an instrument with no linked series says so and asks for nothing' |
| 137 | offline source distinct from market closed | **PASS** | e2e/chart-visual.spec.ts 'the source is offline: the history stays and the badge says OFFLINE'; chart-badges.test.ts 'offline is not market closed' |
| 138 | quality metadata never missing | **PASS** | chart-badges.test.ts 'shows nothing when the server named no source, and the raw id for one it does not know'; market-data.service.test.ts 'knows the seven server words and treats any other word as no data' |

### Reference chart

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 139 | ECB uses line | **PASS** | reference-chart.test.tsx; instrument-page.test.tsx 'a FX_REFERENCE_PAIR is drawn as a reference line, never as candles'; lwc-line-controller.test.ts |
| 140 | Treasury uses line | **PASS*** | instrument-page.test.tsx 'a TREASURY_NOTE is drawn as a reference line, never as candles'. The API links no Treasury instrument to a par-yield series (they are keyed by tenor), so the line says 'No dated reference series is linked to this instrument' instead of guessing |
| 141 | no volume pane | **PASS** | reference-chart.test.tsx 'draws a line of one value per date: no candles, no volume, no session, no timeframe, no live badge' |
| 142 | no fake OHLC | **PASS** | reference-chart.test.tsx (the points are the observations, one per date); reference-series.test.ts 'draws the latest revision of a date' |
| 143 | reference selector hides session | **PASS** | reference-chart.test.tsx (no Session group, no Volume button, no timeframe group) |
| 144 | reference date display correct | **PASS** | reference-chart.test.tsx 'shows the latest date and value, then the date under the pointer, then the latest again' |
| 145 | log disabled if values invalid | **PASS** | reference-chart.test.tsx 'is off, with the reason, when a value is not above zero' and 'falls back to the price scale when the values change so that log no longer makes sense' |

### Accessibility

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 146 | chart region is focusable | **PASS** | price-chart.test.tsx 'PriceChart accessibility layer (05-B8)' 'is a focusable region named for the instrument and the timeframe'; reference-chart.test.tsx 'is a focusable region with a text summary and the keys explained' |
| 147 | accessible name includes instrument/timeframe | **PASS** | price-chart.test.tsx 'loads the daily chart' (group 'Price chart for AAPL, 1D candles') |
| 148 | chart can be left with Tab | **PASS** | e2e/chart.spec.ts 'arrow keys read bars aloud, plus and minus zoom, and Tab leaves the chart' |
| 149 | Left/Right navigates points | **PASS** | use-chart-keyboard.test.tsx 'Left from nothing reads the bar before the newest, and keeps moving'; reference-chart.test.tsx 'Left and Right read the observation they land on, and mark it'; e2e/chart.spec.ts |
| 150 | Home/End works | **PASS** | use-chart-keyboard.test.tsx 'Page keys jump ten bars, Home and End go to the ends'; reference-chart.test.tsx (Home/End) |
| 151 | +/- zoom works | **PASS** | use-chart-keyboard.test.tsx 'plus and minus zoom, and say so'; e2e/chart.spec.ts |
| 152 | focus ring visible | **PASS** | price-chart.test.tsx 'PriceChart accessibility layer (05-B8)' 'has a visible focus ring'; e2e/chart.spec.ts (computed outline) |
| 153 | data-point summary announced on user navigation | **PASS** | use-chart-keyboard.test.tsx 'reads a bar as the canonical values: time in the chosen zone, OHLC, volume'; price-chart.test.tsx 'PriceChart accessibility layer (05-B8)' 'reads the bar the arrow keys land on through a polite live region, and marks it on the chart' |
| 154 | live stream does not announce every tick | **PASS** | price-chart.test.tsx 'PriceChart accessibility layer (05-B8)' 'a live bar changes nothing that is spoken' |
| 155 | no keyboard trap | **PASS** | e2e/chart.spec.ts 'keyboard (05-B8)' (Tab and Shift+Tab); use-chart-keyboard.test.tsx 'never takes Tab, so the region can always be left' |
| 156 | surrounding page axe scan has zero serious/critical | **PASS** | accessibility.spec.ts 'every route' (axe) including the instrument page, dark/light/mobile |
| 157 | manual NVDA/VoiceOver checklist recorded | **OWNER** | OWNER-ACTIONS row 6 |

### Mobile

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 158 | 390x844 chart fits | **PASS** | e2e/chart.spec.ts 'touch (05-B10)' 'the chart fits the screen and its options stay reachable' (390 x 844, no horizontal overflow); e2e/chart-visual.spec.ts 'the chart and its folded options fit a phone' |
| 159 | toolbar remains usable | **PASS** | e2e/chart.spec.ts 'the chart fits the screen and its options stay reachable' (Chart options opens, Log works, targets are at least 24 px tall) |
| 160 | timeframe selection accessible | **PASS** | price-chart.test.tsx 'every timeframe is a real button in an accessible group'; e2e/chart.spec.ts at 390 px |
| 161 | touch pan | **PASS** | e2e/chart.spec.ts 'a vertical drag on the chart scrolls the page; a sideways drag pans; a pinch zooms' (the sideways touch drag changes the canvas) |
| 162 | pinch scale | **PASS** | e2e/chart.spec.ts (two fingers moving apart change the canvas: pinch zoom) |
| 163 | page vertical scroll behavior acceptable | **PASS** | e2e/chart.spec.ts (a vertical touch drag that starts on the chart scrolls the page, both ways; lwc-controller.view.test.ts 'touch (05-B10)': vertTouchDrag is off) |
| 164 | long-press tracking behavior tested | **PASS** | e2e/chart.spec.ts 'a long press tracks the bar under the finger' (the legend shows the bar under the held finger) |
| 165 | volume auto-hide policy if constrained | **PASS** | price-chart.test.tsx 'PriceChart volume on a phone (05-B10, M5.92)' (volume starts off on a phone until chosen; a stored choice wins on any screen) |
| 166 | watchlist drawer open/close resizes/restores chart | **PASS** | e2e/chart.spec.ts 'opening and closing the watchlist drawer resizes the chart and restores it' |

### Theme/visual

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 167 | dark baseline | **PASS** | e2e/chart-visual.spec.ts: baseline chart-dark-chromium-win32.png (seven consecutive identical runs) |
| 168 | light baseline | **PASS** | e2e/chart-visual.spec.ts: baseline chart-light-chromium-win32.png (seven consecutive identical runs) |
| 169 | crosshair baseline | **PASS** | e2e/chart-visual.spec.ts: baseline chart-crosshair-chromium-win32.png (seven consecutive identical runs) |
| 170 | gap baseline | **PASS** | e2e/chart-visual.spec.ts: baseline chart-gap-chromium-win32.png (seven consecutive identical runs) |
| 171 | offline baseline | **PASS** | e2e/chart-visual.spec.ts: baseline chart-offline-chromium-win32.png (seven consecutive identical runs) |
| 172 | delayed BIST baseline | **PASS** | e2e/chart-visual.spec.ts: baseline chart-delayed-bist-chromium-win32.png (seven consecutive identical runs) |
| 173 | reference-line baseline | **PASS** | e2e/chart-visual.spec.ts: baseline chart-reference-line-chromium-win32.png (seven consecutive identical runs) |
| 174 | sidebar-open baseline | **PASS** | e2e/chart-visual.spec.ts: baseline chart-sidebar-open-chromium-win32.png (seven consecutive identical runs) |
| 175 | no screenshot flake from live clock/random data | **PASS** | e2e/chart-visual.spec.ts: every answer mocked, seeded bars (chart-fixtures.ts, no Math.random), fixed clock, silent sockets; seven consecutive identical runs. The first frame (placed from a width the library measures) can differ by a pixel between runs, so the baselines reset the view first (the frame is tested in the controller tests) |
| 176 | chart attribution visible in baseline | **PASS** | e2e/chart-visual.spec.ts 'the library attribution is on the chart in every baseline' (the logo link to tradingview.com is visible; it is in each baseline image) |

### Performance

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 177 | 2k initial bars benchmark | **PASS** | e2e/chart-benchmark.spec.ts (docs/evidence/m05-chart-benchmark.json) 'initial load of 2k candles': mount-to-ready 221 ms, convert 2.6 ms, setData 6.3 ms (target 150 ms) |
| 178 | 10k initial bars benchmark | **PASS** | e2e/chart-benchmark.spec.ts (docs/evidence/m05-chart-benchmark.json) 'initial load of 10k candles': mount-to-ready 303 ms, convert 11.3 ms, setData 12.6 ms (target 500 ms); 20k: 425 ms / 34.1 ms |
| 179 | live update benchmark | **PASS** | e2e/chart-benchmark.spec.ts (docs/evidence/m05-chart-benchmark.json) 'live updates': 10,000 bars held, p95 2.9 ms at 1/s and 2.6 ms at 10/s (target 16 ms), no long task over 50 ms |
| 180 | prepend 1k benchmark | **PASS** | e2e/chart-benchmark.spec.ts (docs/evidence/m05-chart-benchmark.json) 'prepending 1,000 older bars': merge 0.4 ms, setData 13.2 ms (target 250 ms) |
| 181 | crosshair p95 benchmark | **PASS** | e2e/chart-benchmark.spec.ts (docs/evidence/m05-chart-benchmark.json) 'the crosshair, application work per move': p95 0.1 ms, max 0.2 ms over 400 moves (target 8 ms) |
| 182 | no memory leak after 50 mount/unmount cycles | **PASS** | e2e/chart-benchmark.spec.ts (docs/evidence/m05-chart-benchmark.json) 'fifty mounts and unmounts': heap 8 -> 11 MiB (3 MiB growth); price-chart.test.tsx 'fifty mount/unmount cycles leave none behind' (library objects) |
| 183 | loaded bars count under default memory target | **PASS** | chart-bar-store.test.ts 'keeps every visible bar plus buffers and drops the far ends (M5.108)' |
| 184 | range listener no request storm | **PASS** | chart-session.test.ts 'does not start a second request while one is pending (request storm)' |
| 185 | sidebar resize no long layout freeze | **PASS*** | e2e/chart-benchmark.spec.ts (docs/evidence/m05-chart-benchmark.json) 'opening and closing the watchlist sidebar ten times': longest task 79 ms (limit 250 ms), one task over 50 ms in 20 transitions; M5.186 asks that tasks over 50 ms be looked at: not yet traced to a cause |

### Security/integrity

| # | Item | Status | Evidence (test or command that was run) / closing step |
|---|---|---|---|
| 186 | URL timeframe injection rejected | **PASS** | instrument-page.test.tsx 'ignores values it does not know instead of passing them on'; chart-state.test.ts 'ignores unknown or malformed values instead of trusting them' |
| 187 | no raw HTML instrument name | **PASS** | chart-compliance.test.ts 'no source writes raw HTML' |
| 188 | no arbitrary provider URL | **PASS** | chart-bars-fetcher.test.ts 'sends no provider, feed or URL'; no-web-storage.test.ts provider-call audit |
| 189 | no `eval` | **PASS** | chart-compliance.test.ts 'no source evaluates a string as code' |
| 190 | no provider credentials in browser bundle | **PASS** | scripts/bundle-secrets.ts + scripts/bundle-secrets.test.ts (31 tests, every pattern has a positive case and a harmless case); `pnpm build` then `pnpm check:bundle`: scanned 14 files against 21 credential patterns: 0 hits (2026-11-06) |
| 191 | screenshot local only | **PASS** | lib/save-canvas-image.test.ts 'hands the picture to the browser as a local file, then lets the address go' (fetch is stubbed to fail: no request is made); price-chart.test.tsx 'PriceChart save image (05-03)' |
| 192 | chart localStorage contains preferences only | **PASS** | chart-state.test.ts 'stores only the known choice fields: no market values'; no-web-storage.test.ts |
| 193 | stale source data retains timestamp | **PASS** | price-chart.test.tsx 'a stale value says when it last arrived: the answer time less the age the server gave'; chart-badges.test.ts 'offline is not market closed' ('OFFLINE · last update <time>') |
| 194 | build mismatch forces controlled reload | **PASS** | chart-session.test.ts 'a backend lineage change marks the chart for reload and applies nothing' |
| 195 | malformed numeric data rejected | **PASS** | bar-to-lwc.test.ts 'refuses a price the chart could not draw faithfully'; chart-time.test.ts / bar-to-lwc.test.ts malformed ns |


## Closing steps named above

| Step | What | Rows it closes |
|---|---|---|
| 05-B1 | Scale control (Price / Log / % / Indexed) wired to the controller; log disabled with its reason; double-click reset | DoD UX scale; ACC 97-101, 104, 145 |
| 05-B2 | Volume show/hide control | ACC 38; DoD UX volume |
| 05-B3 | Session control (regular / extended) for markets that have one; crypto is fixed 24/7 | DoD UX session; ACC 124-126 |
| 05-B4 | OHLCV legend from the canonical bar (exact decimal strings), safe on undefined time/point/seriesData, coalesced crosshair handler, no page-wide re-render | DoD Data legend; ACC 107-110, 113, 114 |
| 05-B5 | Source and freshness badge, lifecycle badge, status banners, timeframe availability from the source's intraday limit | DoD Data/History/UX source rows; ACC 48, 85, 127-138 |
| 05-B6 | Wire `ChartPreferences`, the route query and viewport memory into the page | ACC 49, 50, 95, 102, 186 |
| 05-B7 | Chart subscribes through the shared `market-socket.ts` (refcounted), Go to latest button, reconnect keeps history | DoD Live; ACC 69-75, 80, 82-85, 87, 90 |
| 05-B8 | Accessibility layer in the DOM: focusable region, keys, visible focus, Tab exits, live region | DoD Accessibility; ACC 146-155 |
| 05-B9 | Reference series drawn as a line (no volume, no session) | DoD Data references; ACC 139-145 |
| 05-B10 | Compact mobile toolbar, touch pan/pinch/long-press, volume auto-hide | DoD UX mobile; ACC 158-165 |
| 05-B11 | Chart visual baselines with fixed data (dark, light, crosshair, gap, offline, delayed BIST, reference line, sidebar open, attribution) | DoD Testing visual; ACC 167-176 |
| 05-B12 | Benchmark harness in a production build with the M5.240 metadata | ACC 177-182, 185 |
| 05-B13 | Playwright layout tests on the real library: window resize, sidebar open/close, 1024 switch, orientation, canvas fits parent, ResizeObserver cleanup, drawer resize | DoD Engine autoSize; ACC 25-32, 39, 166 |
| 05-B14 | Display time-zone control that changes labels only | ACC 123 |
| 05-B15 | Explicit initial viewport (latest N bars) | DoD History initial range; ACC 55, 56 |
| 05-B16 | Make the bundle credential scan an automated check (it was run by hand 2026-11-03; the adapter guards, the explicit range unsubscribe, the margin test and the import-list pin were done) | ACC 190 |
| 05-B17 | Browser Back restores the previous instrument, inactive instrument | ACC 88, 89 |
| 05-B18 | Theme change through `applyOptions` (no remount), scale kept | DoD Engine theme; ACC 103 |
| 05-B19 | Check the M4 bars contract for price adjustment and write down how the chart requests it | DoD Data adjustment; ACC 54 |
| 05-03 | Screenshot export (local only) | ACC 191 |
| 05-04 | Firefox and WebKit runs of the critical chart tests | DoD Testing cross-browser |
