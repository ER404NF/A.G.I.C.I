import { describe, expect, it } from 'vitest'
import type { MarketBar } from '../../../services/market-data.service'
import { bar } from '../test/chart.fixtures'
import { barToLwcCandle, barToLwcVolume, toCanonicalChartBar } from './bar-to-lwc'

const marketBar: MarketBar = {
  startNs: '1700000040000000000',
  endNs: '1700000100000000000',
  open: '10.100000000000000000',
  high: '12',
  low: '9',
  close: '11',
  volume: '100',
  vwap: null,
  tradeCount: null,
  sessionKind: 'REGULAR',
  revision: 2,
  settlementState: 'SETTLED_BY_POLICY',
  aggregationOrigin: 'PROVIDER_NATIVE',
}

describe('toCanonicalChartBar', () => {
  it('keeps the nanosecond identity exact as a bigint and the decimals as strings', () => {
    const canonical = toCanonicalChartBar(marketBar, 'build-1')
    expect(canonical.startNs).toBe(1_700_000_040_000_000_000n)
    expect(canonical.open).toBe('10.100000000000000000')
    expect(canonical).toMatchObject({ revision: 2, buildId: 'build-1' })
  })

  it('rejects a malformed nanosecond timestamp', () => {
    expect(() => toCanonicalChartBar({ ...marketBar, startNs: 'x' })).toThrow(RangeError)
  })

  it('refuses a millisecond-sized timestamp and a JavaScript number as nanoseconds (M5.239 item 9)', () => {
    // 13 digits is what Date.now() gives; read as nanoseconds it would be January 1970
    expect(() => toCanonicalChartBar({ ...marketBar, startNs: '1700000040000' })).toThrow(
      /too small/,
    )
    expect(() => toCanonicalChartBar({ ...marketBar, endNs: '1700000100000' })).toThrow(/too small/)
    const asNumber = { ...marketBar, startNs: 1_700_000_040_000 as unknown as string }
    expect(() => toCanonicalChartBar(asNumber)).toThrow(/not a number/)
    // a real nanosecond timestamp still passes
    expect(toCanonicalChartBar(marketBar).startNs).toBe(1_700_000_040_000_000_000n)
  })

  it('refuses a bar whose high or low is impossible (M5.239 item 15)', () => {
    expect(() => toCanonicalChartBar({ ...marketBar, high: '9' })).toThrow(/impossible bar/)
    expect(() => toCanonicalChartBar({ ...marketBar, low: '12' })).toThrow(/impossible bar/)
    expect(() =>
      toCanonicalChartBar({ ...marketBar, high: '10', low: '10.5', open: '10', close: '10' }),
    ).toThrow(/impossible bar/)
    // a flat bar and a bar touching its own extremes are fine
    expect(() =>
      toCanonicalChartBar({ ...marketBar, open: '10', high: '10', low: '10', close: '10' }),
    ).not.toThrow()
  })
})

describe('barToLwcCandle / barToLwcVolume', () => {
  it('uses canonical UTC seconds as time and numbers for prices', () => {
    expect(barToLwcCandle(bar(0))).toEqual({
      time: 1_700_000_040,
      open: 10,
      high: 12,
      low: 9,
      close: 11,
    })
    expect(barToLwcVolume(bar(0))).toEqual({ time: 1_700_000_040, value: 100 })
  })

  it('a missing volume is a whitespace point, not a zero-height bar', () => {
    const point = barToLwcVolume(bar(0, { volume: null }))
    expect(point).toEqual({ time: 1_700_000_040 })
    expect('value' in point).toBe(false)
  })

  it('refuses a price the chart could not draw faithfully', () => {
    expect(() => barToLwcCandle(bar(0, { high: '99999999999999999999' }))).toThrow(RangeError)
  })
})
