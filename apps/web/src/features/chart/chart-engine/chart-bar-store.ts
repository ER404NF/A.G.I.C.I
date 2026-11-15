// M5.47-M5.50, M5.70-M5.74, M5.106-M5.108: the chart's in-memory bar window, as pure logic.
//
// The store never draws anything. It decides WHAT the controller must do for each change
// (append, update the last bar, update an older bar, ignore, or reconcile) so those rules can be
// tested without a canvas, and so a live tick can never silently corrupt the series.
import type { CanonicalChartBar } from './chart.types'

export type LiveDecision =
  | 'append' // a bar later than the last one: series.update(bar)
  | 'update-last' // same start as the last bar, newer revision: series.update(bar)
  | 'update-historical' // an older KNOWN bar, newer revision: series.update(bar, true)
  | 'ignore-stale' // revision <= the applied one (or an exact duplicate)
  | 'reconcile' // an older bar the chart never had: do not guess, ask for a reload

export type BuildIdChange = 'first' | 'same' | 'changed'

export const DEFAULT_MAX_BARS = 20_000 // M5.107 target
export const SOFT_CAP_BARS = 50_000

function byStart(a: CanonicalChartBar, b: CanonicalChartBar): number {
  return a.startNs < b.startNs ? -1 : a.startNs > b.startNs ? 1 : 0
}

// Sorted, one bar per start, highest revision wins regardless of arrival order (M5.50).
export function mergeBars(
  ...groups: readonly (readonly CanonicalChartBar[])[]
): CanonicalChartBar[] {
  const latest = new Map<bigint, CanonicalChartBar>()
  for (const group of groups) {
    for (const bar of group) {
      const known = latest.get(bar.startNs)
      if (known === undefined || bar.revision > known.revision) latest.set(bar.startNs, bar)
    }
  }
  return [...latest.values()].sort(byStart)
}

export class ChartBarStore {
  private bars: CanonicalChartBar[] = []
  private buildId: string | null = null
  private stale = false

  get size(): number {
    return this.bars.length
  }

  get all(): readonly CanonicalChartBar[] {
    return this.bars
  }

  get earliest(): CanonicalChartBar | undefined {
    return this.bars[0]
  }

  get latest(): CanonicalChartBar | undefined {
    return this.bars.at(-1)
  }

  // True after a lineage change: the local series must be reloaded, not merged (M5.74).
  get isStale(): boolean {
    return this.stale
  }

  // Authoritative load (initial, timeframe/instrument switch, reload): replaces everything and
  // resets the applied revisions.
  replace(bars: readonly CanonicalChartBar[]): readonly CanonicalChartBar[] {
    this.bars = mergeBars(bars)
    this.stale = false
    this.buildId = this.bars.at(-1)?.buildId ?? null
    return this.bars
  }

  // Older history (M5.47): merged with what is loaded; the controller then calls setData ONCE with
  // the result. Returns how many bars were new, which is what the viewport restore needs (M5.48).
  prepend(older: readonly CanonicalChartBar[]): {
    bars: readonly CanonicalChartBar[]
    added: number
  } {
    const before = this.bars.length
    this.bars = mergeBars(older, this.bars)
    return { bars: this.bars, added: this.bars.length - before }
  }

  // One live message (M5.70-M5.73). Applies the change when it is safe and reports what to draw.
  applyLive(bar: CanonicalChartBar): LiveDecision {
    const last = this.bars.at(-1)
    if (last === undefined || bar.startNs > last.startNs) {
      this.bars.push(bar)
      return 'append'
    }
    const index = this.indexOf(bar.startNs)
    if (index === -1) return 'reconcile' // older than the last point and unknown: never `update()` and hope
    const known = this.bars[index]
    if (known === undefined || bar.revision <= known.revision) return 'ignore-stale'
    this.bars[index] = bar
    return bar.startNs === last.startNs ? 'update-last' : 'update-historical'
  }

  // A backend lineage change while the chart is open (M5.74): mark stale so the caller refetches.
  noteBuildId(buildId: string | null): BuildIdChange {
    if (buildId === null) return 'same' // the API did not say: nothing to compare
    if (this.buildId === null) {
      this.buildId = buildId
      return 'first'
    }
    if (buildId === this.buildId) return 'same'
    this.buildId = buildId
    this.stale = true
    return 'changed'
  }

  // M5.108: keep the visible range plus generous buffers, drop the rest only when over the cap.
  // Evicted bars stay in M4 storage and can be fetched again. Never drops a visible bar.
  evictOutside(
    visibleFromNs: bigint,
    visibleToNs: bigint,
    maxBars: number = DEFAULT_MAX_BARS,
  ): number {
    if (this.bars.length <= maxBars) return 0
    const visible = this.bars.filter((b) => b.startNs >= visibleFromNs && b.startNs <= visibleToNs)
    const spare = Math.max(0, Math.floor((maxBars - visible.length) / 2))
    const firstVisible = this.bars.findIndex((b) => b.startNs >= visibleFromNs)
    const start = Math.max(0, (firstVisible === -1 ? this.bars.length : firstVisible) - spare)
    const end = Math.min(this.bars.length, start + Math.max(maxBars, visible.length))
    const kept = this.bars.slice(start, end)
    const dropped = this.bars.length - kept.length
    this.bars = kept
    return dropped
  }

  private indexOf(startNs: bigint): number {
    let low = 0
    let high = this.bars.length - 1
    while (low <= high) {
      const middle = (low + high) >> 1
      const value = this.bars[middle]?.startNs
      if (value === undefined) return -1
      if (value === startNs) return middle
      if (value < startNs) low = middle + 1
      else high = middle - 1
    }
    return -1
  }
}
