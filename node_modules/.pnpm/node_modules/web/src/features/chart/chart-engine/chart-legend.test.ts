import { describe, expect, it } from 'vitest'
import type { CanonicalChartBar } from './chart.types'
import { EMPTY_FIELDS, NO_PRICE, legendFields, trimPadding } from './chart-legend'

function bar(over: Partial<CanonicalChartBar> = {}): CanonicalChartBar {
  return {
    startNs: 1_700_000_000_000_000_000n,
    endNs: 1_700_000_060_000_000_000n,
    open: '189.30',
    high: '190.1250',
    low: '188.9',
    close: '189.9',
    volume: '1234567',
    revision: 1,
    settlementState: 'FINAL',
    buildId: null,
    ...over,
  }
}

describe('OHLCV legend fields (M5.115-M5.118)', () => {
  it('keeps every digit M4 sent that carries value, and invents none', () => {
    const fields = legendFields(bar())
    expect([fields.open, fields.high, fields.low, fields.close]).toEqual([
      '189.30',
      '190.125',
      '188.9', // a price that came with fewer decimals is not padded out
      '189.9',
    ])
  })

  it('drops only the zeros M4 pads a price with, never a digit and never by rounding', () => {
    const padded = bar({ open: '85505.440000000000000000', close: '85486.670000000000000000' })
    const fields = legendFields(padded, 4)
    expect(fields.open).toBe('85505.4400')
    expect(fields.close).toBe('85486.6700')
    expect(fields.body).toBe('-18.7700')
    expect(legendFields(bar({ close: '0.1000000000000000055511' }), 4).close).toBe(
      '0.1000000000000000055511',
    )
  })

  it('does not round a price a float cannot hold', () => {
    const fields = legendFields(bar({ close: '0.1000000000000000055511' }))
    expect(fields.close).toBe('0.1000000000000000055511')
  })

  it('shows the chart time of the bar and its volume abbreviated, with the exact volume kept', () => {
    const fields = legendFields(bar())
    expect(fields.timeSeconds).toBe(1_700_000_000)
    expect(fields.volume).toBe('1.23M')
    expect(fields.volumeExact).toBe('1234567')
  })

  it('a missing volume is a dash, never zero', () => {
    const fields = legendFields(bar({ volume: null }))
    expect(fields.volume).toBe(NO_PRICE)
    expect(fields.volumeExact).toBeNull()
  })

  it('writes the candle body with its sign, exactly, and names the direction', () => {
    expect(legendFields(bar({ open: '10.10', close: '10.35' }))).toMatchObject({
      body: '+0.25',
      direction: 'UP',
    })
    expect(legendFields(bar({ open: '10.35', close: '10.10' }))).toMatchObject({
      body: '-0.25',
      direction: 'DOWN',
    })
    expect(legendFields(bar({ open: '10.10', close: '10.10' }))).toMatchObject({
      body: '0.00',
      direction: 'FLAT',
    })
  })

  it('no bar (an undefined point) is dashes, not a crash and not zeros', () => {
    expect(legendFields(null)).toBe(EMPTY_FIELDS)
    expect(legendFields(undefined)).toBe(EMPTY_FIELDS)
    expect(EMPTY_FIELDS.open).toBe('—')
    expect(EMPTY_FIELDS.direction).toBe('NONE')
  })

  it('a value that is not a decimal shows as a dash for the derived fields instead of throwing', () => {
    const fields = legendFields(bar({ open: 'NaN', volume: 'abc' }))
    expect(fields.body).toBe(NO_PRICE)
    expect(fields.direction).toBe('NONE')
    expect(fields.volume).toBe(NO_PRICE)
    expect(fields.close).toBe('189.9')
  })
})

describe('trimming padding (M5.117)', () => {
  it.each([
    ['10.500000000000000000', 2, '10.50'],
    ['10.500000000000000000', 4, '10.5000'],
    ['10', 2, '10'],
    ['10.0', 2, '10.0'],
    ['10.000000', 0, '10'],
    ['10.123000', 2, '10.123'],
    ['0.000100000', 4, '0.0001'],
    ['-0.500000', 2, '-0.50'],
    ['100', 0, '100'],
    ['100.00', 0, '100'],
  ])('%s keeping %i decimals reads %s', (value, decimals, expected) => {
    expect(trimPadding(value, decimals)).toBe(expected)
  })

  it('never goes below zero decimals', () => {
    expect(trimPadding('5.000', -3)).toBe('5')
  })
})
