import { describe, expect, it } from 'vitest'
import type { Drawing } from './drawing.types'
import {
  effectiveMagnet,
  ohlcCandidates,
  provenanceOf,
  snap,
  weakRadiusPx,
  type SnapBar,
  type SnapCandidate,
} from './drawing-snap'
import {
  ALWAYS_VISIBLE,
  isDrawn,
  isMovable,
  ownedBy,
  validateOwnership,
  validateVisibility,
  visibleOnTimeframe,
  type DrawingOwnership,
} from './drawing-visibility'

const bar: SnapBar = { timeNs: 1_000n, barX: 100, open: '10', high: '12', low: '9', close: '11' }
// 1 price unit = 10 px, price 12 at y=20 .. 9 at y=50
const toY = (price: string): number => (12 - Number(price)) * 10 + 20
const ohlc = ohlcCandidates(bar, toY)
const mouse = { mode: 'STRONG', snapToIndicators: false, pointerKind: 'mouse' } as const

describe('magnet snapping (M7.43-M7.49)', () => {
  it('OFF never snaps and returns the free coordinate', () => {
    const result = snap({ x: 100, y: 33 }, bar, ohlc, { ...mouse, mode: 'OFF' })
    expect(result).toMatchObject({
      snapped: false,
      y: 33,
      price: null,
      timeNs: null,
      source: 'FREE',
    })
  })

  it('STRONG selects each exact OHLC candidate and snaps however far away', () => {
    const result = snap({ x: 300, y: 32 }, bar, ohlc, mouse)
    expect(result).toMatchObject({
      snapped: true,
      timeNs: 1_000n,
      price: '11',
      source: 'OHLC_CLOSE',
    })
    expect(snap({ x: 100, y: 21 }, bar, ohlc, mouse).source).toBe('OHLC_HIGH')
    expect(snap({ x: 100, y: 48 }, bar, ohlc, mouse).source).toBe('OHLC_LOW')
    expect(snap({ x: 100, y: 39 }, bar, ohlc, mouse).source).toBe('OHLC_OPEN')
    expect(snap({ x: 100, y: 31 }, bar, ohlc, mouse).source).toBe('OHLC_CLOSE')
  })

  it('has no snap when there is no eligible bar', () => {
    expect(snap({ x: 100, y: 20 }, null, ohlc, mouse).snapped).toBe(false)
  })

  it('WEAK snaps only inside the radius: 12 px mouse, 18 px touch', () => {
    const weak = { ...mouse, mode: 'WEAK' } as const
    expect(snap({ x: 100, y: 30 }, bar, ohlc, weak).snapped).toBe(true) // exactly on the close
    expect(snap({ x: 100, y: 65 }, bar, ohlc, weak)).toMatchObject({ snapped: false, y: 65 }) // 15 px from the nearest candidate
    expect(snap({ x: 100, y: 65 }, bar, ohlc, { ...weak, pointerKind: 'touch' }).snapped).toBe(true)
    expect(weakRadiusPx('mouse')).toBe(12)
    expect(weakRadiusPx('pen')).toBe(12)
    expect(weakRadiusPx('touch')).toBe(18)
    expect(weakRadiusPx('mouse', 5)).toBe(5)
    expect(snap({ x: 100, y: 34 }, bar, ohlc, { ...weak, weakRadiusPx: 3 }).snapped).toBe(false)
  })

  it('the horizontal distance to the bar counts toward the radius', () => {
    const weak = { ...mouse, mode: 'WEAK' } as const
    expect(snap({ x: 130, y: 20 }, bar, ohlc, weak).snapped).toBe(false) // 30 px sideways
  })

  it('Ctrl/Command inverts the current enablement without storing anything', () => {
    expect(effectiveMagnet('OFF', false)).toBe('OFF')
    expect(effectiveMagnet('OFF', true)).toBe('STRONG')
    expect(effectiveMagnet('WEAK', true)).toBe('OFF')
    expect(effectiveMagnet('STRONG', true)).toBe('OFF')
    expect(effectiveMagnet('WEAK', false)).toBe('WEAK')
  })

  it('snaps to visible indicator candidates only when enabled, and records provenance', () => {
    const ema: SnapCandidate = {
      source: 'INDICATOR',
      price: '10.5',
      priceY: 25,
      instanceId: 'ind-1',
      label: 'EMA',
    }
    const all = [...ohlc, ema]
    const off = snap({ x: 100, y: 26 }, bar, all, mouse)
    expect(off.source).not.toBe('INDICATOR')
    const on = snap({ x: 100, y: 26 }, bar, all, { ...mouse, snapToIndicators: true })
    expect(on).toMatchObject({
      snapped: true,
      price: '10.5',
      source: 'INDICATOR',
      instanceId: 'ind-1',
    })
    expect(provenanceOf(on)).toEqual({ snapSource: 'INDICATOR', snapSourceInstanceId: 'ind-1' })
    expect(provenanceOf(snap({ x: 0, y: 0 }, bar, all, { ...mouse, mode: 'OFF' }))).toEqual({
      snapSource: 'FREE',
      snapSourceInstanceId: null,
    })
  })

  it('ties resolve to the earlier candidate, so OHLC beats an indicator at the same spot', () => {
    const same: SnapCandidate = {
      source: 'INDICATOR',
      price: '12',
      priceY: 20,
      instanceId: 'i',
      label: null,
    }
    const result = snap({ x: 100, y: 20 }, bar, [...ohlc, same], {
      ...mouse,
      snapToIndicators: true,
    })
    expect(result.source).toBe('OHLC_HIGH')
  })
})

describe('timeframe visibility policy (M7.52)', () => {
  it('applies an inclusive min/max range and lets an explicit list override it', () => {
    const range = { ...ALWAYS_VISIBLE, minTimeframeSeconds: 60, maxTimeframeSeconds: 3600 }
    expect(visibleOnTimeframe(range, 60)).toBe(true)
    expect(visibleOnTimeframe(range, 3600)).toBe(true)
    expect(visibleOnTimeframe(range, 30)).toBe(false)
    expect(visibleOnTimeframe(range, 86_400)).toBe(false)
    const explicit = { ...range, explicitTimeframes: [300] }
    expect(visibleOnTimeframe(explicit, 300)).toBe(true)
    expect(visibleOnTimeframe(explicit, 600)).toBe(false)
    expect(visibleOnTimeframe(ALWAYS_VISIBLE, 1)).toBe(true)
  })

  it('validates the policy', () => {
    expect(validateVisibility(ALWAYS_VISIBLE)).toBeNull()
    expect(
      validateVisibility({ ...ALWAYS_VISIBLE, minTimeframeSeconds: 600, maxTimeframeSeconds: 60 }),
    ).toMatch(/exceeds/)
    expect(validateVisibility({ ...ALWAYS_VISIBLE, explicitTimeframes: [] })).toMatch(/empty/)
    expect(validateVisibility({ ...ALWAYS_VISIBLE, minTimeframeSeconds: 0 })).toMatch(/above zero/)
    expect(validateVisibility({ ...ALWAYS_VISIBLE, explicitTimeframes: [1.5] })).toMatch(
      /whole seconds/,
    )
  })
})

describe('ownership (M7.53-M7.56)', () => {
  const base: DrawingOwnership = {
    scope: 'CHART',
    instrumentId: 'AAPL',
    layoutId: 'L1',
    chartId: 'C1',
    paneRole: 'PRICE',
  }

  it('never shows a drawing on another instrument, whatever the scope', () => {
    const view = { instrumentId: 'NVDA', layoutId: 'L1', chartId: 'C1' }
    for (const scope of ['CHART', 'LAYOUT_SYMBOL', 'GLOBAL_SYMBOL'] as const) {
      expect(ownedBy({ ...base, scope }, view)).toBe(false)
    }
  })

  it('CHART is one chart, LAYOUT_SYMBOL is the layout, GLOBAL_SYMBOL is every layout', () => {
    const sameChart = { instrumentId: 'AAPL', layoutId: 'L1', chartId: 'C1' }
    const otherChart = { instrumentId: 'AAPL', layoutId: 'L1', chartId: 'C2' }
    const otherLayout = { instrumentId: 'AAPL', layoutId: 'L2', chartId: 'C9' }
    expect(ownedBy(base, sameChart)).toBe(true)
    expect(ownedBy(base, otherChart)).toBe(false)
    expect(ownedBy({ ...base, scope: 'LAYOUT_SYMBOL' }, otherChart)).toBe(true)
    expect(ownedBy({ ...base, scope: 'LAYOUT_SYMBOL' }, otherLayout)).toBe(false)
    expect(
      ownedBy({ ...base, scope: 'GLOBAL_SYMBOL', layoutId: null, chartId: null }, otherLayout),
    ).toBe(true)
  })

  it('validates required identifiers and the v1 pane restriction', () => {
    expect(validateOwnership(base)).toBeNull()
    expect(validateOwnership({ ...base, instrumentId: '' })).toMatch(/instrument/)
    expect(validateOwnership({ ...base, layoutId: null })).toMatch(/layout/)
    expect(validateOwnership({ ...base, chartId: null })).toMatch(/chart/)
    expect(
      validateOwnership({ ...base, scope: 'GLOBAL_SYMBOL', layoutId: null, chartId: null }),
    ).toBeNull()
    expect(validateOwnership({ ...base, paneRole: 'VOLUME' })).toMatch(/PRICE/)
  })
})

describe('hide and lock (M7.50-M7.51)', () => {
  const drawing: Drawing = {
    id: 'd1',
    tool: 'TREND_LINE',
    anchors: [],
    style: {},
    locked: false,
    hidden: false,
    visibleTimeframes: null,
    zIndex: 0,
    text: null,
    version: 1,
  }
  const off = { hideAll: false, lockAll: false }

  it('global hide hides everything without mutating any drawing', () => {
    const snapshot = JSON.stringify(drawing)
    expect(isDrawn(drawing, { ...off, hideAll: true }, 60)).toBe(false)
    expect(JSON.stringify(drawing)).toBe(snapshot)
    expect(isDrawn(drawing, off, 60)).toBe(true)
    expect(isDrawn({ ...drawing, hidden: true }, off, 60)).toBe(false)
    expect(isDrawn({ ...drawing, visibleTimeframes: [300] }, off, 60)).toBe(false)
    expect(isDrawn({ ...drawing, visibleTimeframes: [300] }, off, 300)).toBe(true)
  })

  it('locked (per drawing or globally) means not movable', () => {
    expect(isMovable(drawing, off)).toBe(true)
    expect(isMovable({ ...drawing, locked: true }, off)).toBe(false)
    expect(isMovable(drawing, { ...off, lockAll: true })).toBe(false)
  })
})
