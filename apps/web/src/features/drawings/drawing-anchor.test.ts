import { describe, expect, it } from 'vitest'
import { anchorFromPoint, priceToDecimalString, type AnchorSource } from './drawing-anchor'
import { createTimeAxis } from './drawing-time-axis'

const DAY = 86_400_000_000_000n
const T0 = 1_700_000_000_000_000_000n
const axis = createTimeAxis([T0, T0 + DAY, T0 + 2n * DAY], DAY)

// 10 px per bar, price = 100 - y/2
const source = (over: Partial<AnchorSource> = {}): AnchorSource => ({
  axis,
  logicalAt: (x) => x / 10,
  priceAt: (y) => 100 - y / 2,
  ...over,
})

describe('priceToDecimalString (M7.3)', () => {
  it('produces plain decimal strings with trailing zeros dropped', () => {
    expect(priceToDecimalString(187.25)).toBe('187.25')
    expect(priceToDecimalString(100)).toBe('100')
    expect(priceToDecimalString(0.00001234)).toBe('0.00001234')
    expect(priceToDecimalString(-5.5)).toBe('-5.5')
  })

  it('never produces an exponent, "-0", or a value the server would refuse', () => {
    expect(priceToDecimalString(1e-12)).toBe('0')
    expect(priceToDecimalString(-1e-12)).toBe('0')
    expect(priceToDecimalString(Number.NaN)).toBeNull()
    expect(priceToDecimalString(Number.POSITIVE_INFINITY)).toBeNull()
    expect(priceToDecimalString(2e15)).toBeNull()
    expect(priceToDecimalString(123456789.12345678)).toMatch(/^\d+(\.\d+)?$/)
  })
})

describe('anchorFromPoint (M7.2, M7.6)', () => {
  it('a two-axis tool keeps a bar-snapped time and the price', () => {
    const anchor = anchorFromPoint(source(), { x: 14, y: 50 }, 'TREND_LINE')!
    expect(anchor.timeNs).toBe(T0 + DAY) // 1.4 rounds to bar 1
    expect(anchor.price).toBe('75')
    expect(anchor.paneRole).toBe('PRICE')
  })

  it('snaps to the nearer bar on either side of the midpoint', () => {
    expect(anchorFromPoint(source(), { x: 4, y: 0 }, 'TREND_LINE')!.timeNs).toBe(T0)
    expect(anchorFromPoint(source(), { x: 6, y: 0 }, 'TREND_LINE')!.timeNs).toBe(T0 + DAY)
  })

  it('a horizontal line has only a price; a vertical line only a time', () => {
    const horizontal = anchorFromPoint(source(), { x: 14, y: 50 }, 'HORIZONTAL_LINE')!
    expect(horizontal).toMatchObject({ timeNs: null, price: '75' })
    const vertical = anchorFromPoint(source(), { x: 14, y: 50 }, 'VERTICAL_LINE')!
    expect(vertical).toMatchObject({ timeNs: T0 + DAY, price: null })
  })

  it('places a point beyond the last bar by extrapolating the bar step', () => {
    const anchor = anchorFromPoint(source(), { x: 50, y: 0 }, 'TREND_LINE')!
    expect(anchor.timeNs).toBe(T0 + 5n * DAY)
  })

  it('returns null when the chart cannot answer yet, instead of inventing a coordinate', () => {
    expect(
      anchorFromPoint(source({ logicalAt: () => null }), { x: 1, y: 1 }, 'TREND_LINE'),
    ).toBeNull()
    expect(
      anchorFromPoint(source({ priceAt: () => null }), { x: 1, y: 1 }, 'TREND_LINE'),
    ).toBeNull()
    expect(anchorFromPoint(source({ axis: null }), { x: 1, y: 1 }, 'TREND_LINE')).toBeNull()
    // a price-only tool does not need the time axis at all
    expect(
      anchorFromPoint(source({ axis: null }), { x: 1, y: 50 }, 'HORIZONTAL_LINE'),
    ).not.toBeNull()
  })
})
