import { describe, expect, it } from 'vitest'
import { bar, bars } from '../test/chart.fixtures'
import { ChartBarStore, mergeBars } from './chart-bar-store'

describe('mergeBars', () => {
  it('sorts, dedupes by start and keeps the highest revision whatever the arrival order', () => {
    const merged = mergeBars(
      [bar(2, { revision: 3, close: '13' }), bar(0)],
      [bar(2, { revision: 1, close: '99' }), bar(1)],
    )
    expect(merged.map((b) => b.startNs)).toEqual([bar(0).startNs, bar(1).startNs, bar(2).startNs])
    expect(merged[2]?.close).toBe('13')
  })
})

describe('ChartBarStore.applyLive', () => {
  it('appends a later bar', () => {
    const store = new ChartBarStore()
    store.replace(bars(3))
    expect(store.applyLive(bar(3))).toBe('append')
    expect(store.size).toBe(4)
  })

  it('updates the last bar on a newer revision and ignores an old or equal one (M5.72)', () => {
    const store = new ChartBarStore()
    store.replace(bars(3))
    expect(store.applyLive(bar(2, { revision: 2, close: '12' }))).toBe('update-last')
    expect(store.latest?.close).toBe('12')
    expect(store.applyLive(bar(2, { revision: 2, close: '50' }))).toBe('ignore-stale')
    expect(store.applyLive(bar(2, { revision: 1, close: '50' }))).toBe('ignore-stale')
    expect(store.latest?.close).toBe('12')
  })

  it('updates an older KNOWN bar through the historical path (M5.71)', () => {
    const store = new ChartBarStore()
    store.replace(bars(5))
    expect(store.applyLive(bar(1, { revision: 2, close: '10.5' }))).toBe('update-historical')
    expect(store.all[1]?.close).toBe('10.5')
    expect(store.size).toBe(5)
  })

  it('asks for reconciliation instead of guessing when an older bar is unknown (M5.73)', () => {
    const store = new ChartBarStore()
    store.replace([bar(0), bar(2), bar(4)])
    expect(store.applyLive(bar(1))).toBe('reconcile')
    expect(store.size).toBe(3) // nothing was inserted
  })

  it('starts an empty series with the first bar', () => {
    const store = new ChartBarStore()
    expect(store.applyLive(bar(0))).toBe('append')
    expect(store.size).toBe(1)
  })
})

describe('ChartBarStore.prepend', () => {
  it('merges older bars once and reports how many were new (for viewport restore)', () => {
    const store = new ChartBarStore()
    store.replace(bars(5, 10))
    const result = store.prepend([...bars(10, 0), bar(10)]) // overlaps the first loaded bar
    expect(result.added).toBe(10)
    expect(result.bars).toHaveLength(15)
    expect(store.earliest?.startNs).toBe(bar(0).startNs)
  })

  it('a duplicate older page changes nothing', () => {
    const store = new ChartBarStore()
    store.replace(bars(5, 10))
    store.prepend(bars(5, 5))
    expect(store.prepend(bars(5, 5)).added).toBe(0)
  })
})

describe('ChartBarStore lineage (build id)', () => {
  it('a different build id marks the series stale so it is reloaded, not merged (M5.74)', () => {
    const store = new ChartBarStore()
    store.replace([bar(0, { buildId: 'build-a' })])
    expect(store.noteBuildId('build-a')).toBe('same')
    expect(store.isStale).toBe(false)
    expect(store.noteBuildId('build-b')).toBe('changed')
    expect(store.isStale).toBe(true)
    store.replace([bar(0, { buildId: 'build-b' })]) // an authoritative reload clears it
    expect(store.isStale).toBe(false)
  })

  it('an unknown build id is not treated as a change', () => {
    const store = new ChartBarStore()
    store.replace(bars(2))
    expect(store.noteBuildId(null)).toBe('same')
    expect(store.noteBuildId('first')).toBe('first')
  })
})

describe('ChartBarStore.evictOutside', () => {
  it('does nothing under the cap', () => {
    const store = new ChartBarStore()
    store.replace(bars(100))
    expect(store.evictOutside(bar(40).startNs, bar(60).startNs, 200)).toBe(0)
  })

  it('keeps every visible bar plus buffers and drops the far ends (M5.108)', () => {
    const store = new ChartBarStore()
    store.replace(bars(1000))
    const dropped = store.evictOutside(bar(480).startNs, bar(520).startNs, 200)
    expect(dropped).toBeGreaterThan(0)
    expect(store.size).toBeLessThanOrEqual(200)
    const starts = store.all.map((b) => b.startNs)
    for (let i = 480; i <= 520; i++) expect(starts).toContain(bar(i).startNs)
  })

  it('never drops a visible bar even when the visible range exceeds the cap', () => {
    const store = new ChartBarStore()
    store.replace(bars(300))
    store.evictOutside(bar(0).startNs, bar(299).startNs, 100)
    expect(store.size).toBe(300)
  })
})
