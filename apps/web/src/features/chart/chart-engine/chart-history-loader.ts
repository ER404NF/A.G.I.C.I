// M5.44-M5.51, M5.187-M5.189: when and what older history to ask M4 for, as a small state machine.
//
// It owns no network code: the caller performs the request and reports back. What it guarantees:
// * never more than one older-history request in flight (a burst of range-change events while a
//   request is pending starts nothing);
// * the request window is derived from the earliest CANONICAL bar, not from any display text;
// * a response for a previous instrument/timeframe (an old generation) is ignored;
// * an exhausted source is not asked again until it is explicitly reopened;
// * a failure backs off before the next automatic retry.

export type HistoryState =
  'IDLE' | 'PREFETCHING' | 'EXHAUSTED' | 'RETRYABLE_ERROR' | 'BLOCKED_BY_SOURCE'

export const MIN_PREFETCH_BARS = 100 // M5.188: bounded 100-500
export const MAX_PREFETCH_BARS = 500
export const DEFAULT_BATCH_BARS = 1000 // M5.187: 500-2,000 per request
export const RETRY_COOLDOWN_MS = 5000

const NS_PER_SECOND = 1_000_000_000n

// threshold >= visible_bars * 0.5, clamped to [100, 500]
export function prefetchThreshold(visibleBars: number): number {
  return Math.min(MAX_PREFETCH_BARS, Math.max(MIN_PREFETCH_BARS, Math.ceil(visibleBars * 0.5)))
}

export interface HistoryWindow {
  startNs: bigint // inclusive
  endNs: bigint // exclusive: the earliest loaded canonical bar start
}

export interface HistoryTicket {
  generation: number
  window: HistoryWindow
}

export interface HistoryResult {
  barsReturned: number
  // M4 coverage says data does not go back further than the requested window start.
  reachedCoverageStart: boolean
}

export interface HistoryLoaderOptions {
  timeframeSeconds: number
  batchBars?: number
  now?: () => number
}

export class HistoryLoader {
  private current: HistoryState = 'IDLE'
  private generationCounter = 0
  private failedAt: number | null = null
  private readonly batchBars: number
  private readonly timeframeSeconds: number
  private readonly now: () => number

  constructor(options: HistoryLoaderOptions) {
    this.timeframeSeconds = options.timeframeSeconds
    this.batchBars = options.batchBars ?? DEFAULT_BATCH_BARS
    this.now = options.now ?? Date.now
  }

  get state(): HistoryState {
    return this.current
  }

  get generation(): number {
    return this.generationCounter
  }

  // Should the visible range trigger a request? (M5.45)
  shouldRequest(barsBefore: number, visibleBars: number): boolean {
    if (barsBefore >= prefetchThreshold(visibleBars)) return false
    if (this.current === 'IDLE') return true
    if (this.current === 'RETRYABLE_ERROR') {
      return this.failedAt !== null && this.now() - this.failedAt >= RETRY_COOLDOWN_MS
    }
    return false // PREFETCHING (storm guard), EXHAUSTED, BLOCKED_BY_SOURCE
  }

  // The window to ask for, or null when nothing may be requested right now (M5.46, M5.189).
  begin(earliestLoadedStartNs: bigint): HistoryTicket | null {
    if (this.current !== 'IDLE' && !this.retryDue()) return null
    const span = BigInt(this.batchBars) * BigInt(this.timeframeSeconds) * NS_PER_SECOND
    this.current = 'PREFETCHING'
    return {
      generation: this.generationCounter,
      window: { startNs: earliestLoadedStartNs - span, endNs: earliestLoadedStartNs },
    }
  }

  // Returns false when the ticket belongs to an old generation (its data must be dropped).
  complete(ticket: HistoryTicket, result: HistoryResult): boolean {
    if (ticket.generation !== this.generationCounter) return false
    this.failedAt = null
    // an empty window is NOT exhaustion (a weekend or holiday gap is empty): only M4's coverage
    // start says the beginning was reached
    this.current = result.reachedCoverageStart ? 'EXHAUSTED' : 'IDLE'
    return true
  }

  fail(ticket: HistoryTicket): boolean {
    if (ticket.generation !== this.generationCounter) return false
    this.failedAt = this.now()
    this.current = 'RETRYABLE_ERROR'
    return true
  }

  // The source cannot provide older data (policy/limit): no automatic retries.
  blockBySource(ticket: HistoryTicket): boolean {
    if (ticket.generation !== this.generationCounter) return false
    this.current = 'BLOCKED_BY_SOURCE'
    return true
  }

  // Instrument / timeframe / session / adjustment changed: everything in flight is obsolete.
  reset(): void {
    this.generationCounter += 1
    this.current = 'IDLE'
    this.failedAt = null
  }

  // New data may exist further back (cache invalidated): allow requests again (M5.51).
  reopen(): void {
    if (this.current === 'EXHAUSTED' || this.current === 'BLOCKED_BY_SOURCE') this.current = 'IDLE'
  }

  private retryDue(): boolean {
    return (
      this.current === 'RETRYABLE_ERROR' &&
      this.failedAt !== null &&
      this.now() - this.failedAt >= RETRY_COOLDOWN_MS
    )
  }
}
