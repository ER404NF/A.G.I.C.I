import { describe, expect, it } from 'vitest'
import {
  decimalToChartNumber,
  decimalToChartNumberOrNull,
  MAX_CHART_MAGNITUDE,
  nsToMilliseconds,
  subtractDecimals,
} from './decimal'

describe('decimalToChartNumber', () => {
  it('converts plain and negative decimals', () => {
    expect(decimalToChartNumber('187.250')).toBe(187.25)
    expect(decimalToChartNumber('-0.5')).toBe(-0.5)
    expect(decimalToChartNumber('100')).toBe(100)
  })

  it.each(['', 'abc', '1e5', 'NaN', 'Infinity', '1.', '.5', ' 1', '1 ', '--1', '1,5'])(
    'rejects %j as not a decimal string',
    (value) => {
      expect(() => decimalToChartNumber(value)).toThrow(RangeError)
    },
  )

  it('rejects magnitudes a chart cannot show faithfully', () => {
    expect(decimalToChartNumber(String(MAX_CHART_MAGNITUDE))).toBe(MAX_CHART_MAGNITUDE)
    expect(() => decimalToChartNumber('1000000000000001')).toThrow(RangeError)
    expect(() => decimalToChartNumber('9'.repeat(400))).toThrow(RangeError) // overflows to Infinity
  })

  it('keeps a missing value missing instead of drawing it as zero', () => {
    expect(decimalToChartNumberOrNull(null)).toBeNull()
    expect(decimalToChartNumberOrNull('0')).toBe(0)
  })
})

describe('nsToMilliseconds', () => {
  it('reads a nanosecond string above 2^53 without losing the milliseconds', () => {
    expect(nsToMilliseconds('1700000040123456789')).toBe(1700000040123)
  })

  it('rejects anything that is not digits', () => {
    expect(() => nsToMilliseconds('1.5')).toThrow(RangeError)
    expect(() => nsToMilliseconds('-1')).toThrow(RangeError)
    expect(() => nsToMilliseconds('')).toThrow(RangeError)
  })
})

describe('subtractDecimals', () => {
  it.each([
    ['187.25', '187.10', '0.15'],
    ['10', '12.5', '-2.5'],
    ['0.1', '0.3', '-0.2'], // no binary floating-point noise
    ['1', '1', '0'],
    ['-1.5', '-2', '0.5'],
    ['100', '0.001', '99.999'],
  ])('%s - %s = %s', (a, b, expected) => {
    expect(subtractDecimals(a, b)).toBe(expected)
  })

  it('rejects a non-decimal operand', () => {
    expect(() => subtractDecimals('x', '1')).toThrow(RangeError)
  })
})
