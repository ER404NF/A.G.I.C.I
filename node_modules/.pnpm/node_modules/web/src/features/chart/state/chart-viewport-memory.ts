// M5.80: per-instrument viewport memory for ONE app session (AAPL -> NVDA -> AAPL restores AAPL).
// In memory only: nothing about a viewport is persisted to browser storage, and it is dropped with
// the private data on sign-out. The store is a small LRU so it cannot grow without bound.

// The visible range as canonical UTC seconds (never display-shifted) plus the bar count, so a
// restore works even after older bars were prepended.
export interface StoredViewport {
  fromSeconds: number
  toSeconds: number
  followLive: boolean
}

export const MAX_REMEMBERED_VIEWPORTS = 50

function keyOf(instrumentId: string, timeframe: string, session: string): string {
  return `${instrumentId}|${timeframe}|${session}`
}

export class ViewportMemory {
  private readonly entries = new Map<string, StoredViewport>()
  private readonly capacity: number

  constructor(capacity: number = MAX_REMEMBERED_VIEWPORTS) {
    this.capacity = capacity
  }

  remember(
    instrumentId: string,
    timeframe: string,
    session: string,
    viewport: StoredViewport,
  ): void {
    const key = keyOf(instrumentId, timeframe, session)
    this.entries.delete(key) // re-insert as the newest
    this.entries.set(key, viewport)
    while (this.entries.size > this.capacity) {
      const oldest = this.entries.keys().next().value
      if (oldest === undefined) break
      this.entries.delete(oldest)
    }
  }

  recall(instrumentId: string, timeframe: string, session: string): StoredViewport | null {
    const key = keyOf(instrumentId, timeframe, session)
    const found = this.entries.get(key)
    if (found === undefined) return null
    this.entries.delete(key)
    this.entries.set(key, found) // recently used stays
    return found
  }

  clear(): void {
    this.entries.clear()
  }

  get size(): number {
    return this.entries.size
  }
}
