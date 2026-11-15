// M5.36-M5.37, M5.47-M5.48, M5.70-M5.75, M5.154: the orchestration of ONE chart's data, with no
// canvas and no chart library. A real controller implements `ChartControllerPort`; the session
// decides WHEN to call it, so the race and anchoring rules (M5.190-M5.194) are tested against a
// fake port instead of a browser.
//
// Every asynchronous result is checked against a request token before it may touch anything: a late
// AAPL/1m answer arriving after the user chose NVDA/15m changes nothing.
import { barToLwcCandle, barToLwcVolume } from '../adapters/bar-to-lwc'
import type {
  CanonicalChartBar,
  ChartDataRequestState,
  ChartLifecycleState,
  ChartSessionMode,
  ChartTimeframe,
  FollowState,
} from './chart.types'
import { ChartBarStore } from './chart-bar-store'
import { nextFollowState, RequestGuard, type RequestToken } from './chart-follow'
import { HistoryLoader, type HistoryState, type HistoryWindow } from './chart-history-loader'
import { timed } from './chart-perf'
import { transition } from './chart-state'
import { TIMEFRAME_SECONDS } from './chart-timeframes'

export interface ChartIdentity {
  instrumentId: string
  timeframe: ChartTimeframe
  session: ChartSessionMode
}

// The canonical time range on screen (never display-shifted): what a restore needs to put the same
// candle back under the same place after older data was merged in.
export interface VisibleRange {
  fromNs: bigint
  toNs: bigint
}

export interface ChartControllerPort {
  setData(bars: readonly CanonicalChartBar[]): void
  update(bar: CanonicalChartBar, historical: boolean): void
  restoreViewport(range: VisibleRange): void
  scrollToRealtime(): void
}

export interface BarsPage {
  bars: readonly CanonicalChartBar[]
  // M4 coverage says data does not go back beyond the requested window start.
  reachedCoverageStart: boolean
}

// `window` is null for the initial load (the caller picks the default window) and the older
// range for a history page. `signal` aborts when the user switches away.
export interface BarsRequest {
  identity: ChartIdentity
  window: HistoryWindow | null
  signal: AbortSignal
}

export type FetchBars = (request: BarsRequest) => Promise<BarsPage>

export interface RangeReport {
  barsBefore: number // bars to the left of the viewport
  barsAfter: number // bars between the viewport's right edge and the newest bar
  visibleBars: number
  range: VisibleRange
}

export type LiveOutcome =
  | 'applied'
  | 'ignored' // stale revision, another instrument/timeframe, or nothing loaded
  | 'rejected' // the bar could not be drawn faithfully: nothing was changed
  | 'reconcile' // an unknown older bar: the caller should reload
  | 'stale' // the backend lineage changed: the caller should reload

export interface SessionSnapshot {
  identity: ChartIdentity | null
  lifecycle: ChartLifecycleState
  dataRequest: ChartDataRequestState
  follow: FollowState
  history: HistoryState
  barCount: number
  needsReload: boolean
  error: string | null
}

export class ChartSession {
  private readonly port: ChartControllerPort
  private readonly fetchBars: FetchBars
  private readonly now: () => number
  private readonly guard = new RequestGuard()
  private readonly store = new ChartBarStore()
  private loader: HistoryLoader | null = null
  private identity: ChartIdentity | null = null
  private lifecycle: ChartLifecycleState = 'MOUNTED_EMPTY'
  private dataRequest: ChartDataRequestState = 'IDLE'
  private follow: FollowState = 'FOLLOW_LIVE'
  private visible: VisibleRange | null = null
  private needsReload = false
  private error: string | null = null
  private readonly listeners = new Set<() => void>()
  private catchUpAbort: AbortController | null = null

  constructor(port: ChartControllerPort, fetchBars: FetchBars, now: () => number = Date.now) {
    this.port = port
    this.fetchBars = fetchBars
    this.now = now
  }

  snapshot(): SessionSnapshot {
    return {
      identity: this.identity,
      lifecycle: this.lifecycle,
      dataRequest: this.dataRequest,
      follow: this.follow,
      history: this.loader?.state ?? 'IDLE',
      barCount: this.store.size,
      needsReload: this.needsReload,
      error: this.error,
    }
  }

  // The canonical time span currently held (first bar start to last bar end), or null when empty.
  // Indicator calculations use it, so they cover exactly what the chart shows.
  loadedRange(): { startNs: bigint; endNs: bigint } | null {
    const first = this.store.earliest
    const last = this.store.latest
    return first === undefined || last === undefined
      ? null
      : { startNs: first.startNs, endNs: last.endNs }
  }

  onChange(listener: () => void): () => void {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  // Load (or switch to) an identity. Handles the first load, an instrument switch and a timeframe
  // or session switch identically; the previous identity's requests are invalidated first.
  async load(next: ChartIdentity): Promise<void> {
    const previous = this.identity
    this.catchUpAbort?.abort() // a catch-up of the old identity must not land on the new one
    if (previous !== null && previous.instrumentId !== next.instrumentId) {
      this.guard.switchInstrument()
      this.dataRequest = 'SWITCHING_INSTRUMENT'
    } else if (previous !== null) {
      this.guard.switchTimeframe() // timeframe or session change
      this.dataRequest = 'SWITCHING_TIMEFRAME'
    } else {
      this.dataRequest = 'INITIAL_LOADING'
    }
    this.identity = next
    this.loader?.reset()
    this.loader = new HistoryLoader({
      timeframeSeconds: TIMEFRAME_SECONDS[next.timeframe],
      now: this.now,
    })
    this.visible = null
    this.needsReload = false
    this.error = null
    this.follow = 'FOLLOW_LIVE'
    this.lifecycle = transition(this.lifecycle, { type: 'LOAD_START' }).state
    this.notify()

    const token = this.guard.begin()
    try {
      const page = await this.fetchBars({ identity: next, window: null, signal: token.signal })
      if (!this.isCurrent(token, next)) return // a newer choice won; this answer is dropped
      const bars = this.store.replace(page.bars)
      this.port.setData(bars) // replace series data ONCE
      this.dataRequest = 'IDLE'
      this.lifecycle = transition(this.lifecycle, {
        type: 'LOAD_OK',
        live: this.follow === 'FOLLOW_LIVE',
        gaps: false,
      }).state
      if (page.reachedCoverageStart) this.markExhausted(bars)
    } catch (failure) {
      if (!this.isCurrent(token, next)) return // an aborted request is not an error
      this.error = failure instanceof Error ? failure.message : 'the data request failed'
      this.dataRequest = 'ERROR'
      this.lifecycle = transition(this.lifecycle, { type: 'LOAD_FAILED' }).state
    }
    this.notify()
  }

  // The controller reports the visible range whenever it changes (throttled by the controller).
  // Updates the follow mode, and asks for older history when the left edge gets close.
  async onVisibleRange(report: RangeReport): Promise<void> {
    if (this.identity === null || this.loader === null) return
    this.visible = report.range
    const followed = nextFollowState(this.follow, report.barsAfter)
    if (followed !== this.follow) {
      this.follow = followed
      this.lifecycle = transition(this.lifecycle, {
        type: followed === 'FOLLOW_LIVE' ? 'GO_LIVE' : 'GO_HISTORICAL',
      }).state
      this.notify()
    }
    if (this.loader.shouldRequest(report.barsBefore, report.visibleBars)) {
      await this.requestOlder()
    }
  }

  private async requestOlder(): Promise<void> {
    const identity = this.identity
    const loader = this.loader
    const earliest = this.store.earliest
    if (identity === null || loader === null || earliest === undefined) return
    const ticket = loader.begin(earliest.startNs)
    if (ticket === null) return // one request in flight at a time
    const token = this.guard.begin()
    this.dataRequest = 'PREPENDING_HISTORY'
    this.notify()
    try {
      const page = await this.fetchBars({
        identity,
        window: ticket.window,
        signal: token.signal,
      })
      if (!this.isCurrent(token, identity)) return
      const accepted = loader.complete(ticket, {
        barsReturned: page.bars.length,
        reachedCoverageStart: page.reachedCoverageStart,
      })
      if (!accepted) return
      // capture BEFORE the merge so the same candle can be put back afterwards (M5.48)
      const anchor = this.visible
      const merged = timed('prepend-merge', () => this.store.prepend(page.bars))
      if (merged.added > 0) {
        timed('prepend-setData', () => {
          this.port.setData(merged.bars) // controlled setData with the merged window, once
          if (anchor !== null) this.port.restoreViewport(anchor)
        })
      }
    } catch (failure) {
      if (!this.isCurrent(token, identity)) return
      loader.fail(ticket)
      this.error = failure instanceof Error ? failure.message : 'older history failed to load'
    }
    if (this.isCurrentIdentity(identity)) this.dataRequest = 'IDLE'
    this.notify()
  }

  // One live bar from the browser socket. `instrumentId` must match: nothing of another
  // instrument may reach this chart (M5.193).
  onLive(instrumentId: string, bar: CanonicalChartBar): LiveOutcome {
    if (this.identity === null || instrumentId !== this.identity.instrumentId) return 'ignored'
    // M5.154: validate every conversion FIRST so a failing bar never half-applies (no pane mismatch)
    try {
      barToLwcCandle(bar)
      barToLwcVolume(bar)
    } catch (failure) {
      this.error = failure instanceof Error ? failure.message : 'a bar could not be drawn'
      this.notify()
      return 'rejected'
    }
    if (this.store.noteBuildId(bar.buildId) === 'changed') {
      this.needsReload = true // never merge incompatible lineages blindly (M5.74)
      this.notify()
      return 'stale'
    }
    const decision = this.store.applyLive(bar)
    switch (decision) {
      case 'append':
        this.port.update(bar, false)
        this.notify() // a new bar: the count, the loaded range and what is calculated over it changed
        return 'applied'
      case 'update-last':
        this.port.update(bar, false)
        return 'applied'
      case 'update-historical':
        this.port.update(bar, true)
        return 'applied'
      case 'ignore-stale':
        return 'ignored'
      case 'reconcile':
        this.needsReload = true
        this.notify()
        return 'reconcile'
    }
  }

  // M5.159: after the app's own socket reconnects, ask M4 for its canonical latest state and fold in
  // only what is at or after the newest bar held, through the same path as a live bar (so a stale
  // revision is ignored and a lineage change still asks for a reload). Nothing held is replaced or
  // erased, and a failed catch-up changes nothing: the next reconnect tries again.
  async catchUp(): Promise<void> {
    const identity = this.identity
    const latest = this.store.latest
    if (identity === null || latest === undefined) return
    this.catchUpAbort?.abort()
    const controller = new AbortController()
    this.catchUpAbort = controller
    let page: BarsPage
    try {
      page = await this.fetchBars({ identity, window: null, signal: controller.signal })
    } catch {
      return
    }
    if (controller.signal.aborted) return // a newer catch-up, a new identity (load) or destroy
    for (const bar of page.bars) {
      if (bar.startNs >= latest.startNs) this.onLive(identity.instrumentId, bar)
    }
  }

  // "Go to latest": back to the newest bar and back to following.
  goToLatest(): void {
    this.port.scrollToRealtime()
    this.follow = 'FOLLOW_LIVE'
    this.lifecycle = transition(this.lifecycle, { type: 'GO_LIVE' }).state
    this.notify()
  }

  destroy(): void {
    this.catchUpAbort?.abort()
    this.guard.switchInstrument() // abort anything in flight
    this.lifecycle = transition(this.lifecycle, { type: 'DESTROY' }).state
    this.listeners.clear()
  }

  private markExhausted(bars: readonly CanonicalChartBar[]): void {
    const loader = this.loader
    const first = bars[0]
    if (loader === null || first === undefined) return
    const ticket = loader.begin(first.startNs)
    if (ticket !== null) loader.complete(ticket, { barsReturned: 0, reachedCoverageStart: true })
  }

  private isCurrent(token: RequestToken, identity: ChartIdentity): boolean {
    return token.isCurrent() && this.isCurrentIdentity(identity)
  }

  private isCurrentIdentity(identity: ChartIdentity): boolean {
    return this.identity === identity
  }

  private notify(): void {
    for (const listener of this.listeners) listener()
  }
}
