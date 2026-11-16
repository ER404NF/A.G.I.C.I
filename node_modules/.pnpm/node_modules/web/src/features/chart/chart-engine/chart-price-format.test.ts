import { describe, expect, it } from 'vitest'
import {
  candleBody,
  createPriceFormatter,
  formatPrice,
  formatVolume,
  scaleModeAvailability,
} from './chart-price-format'

describe('createPriceFormatter (M5.96)', () => {
  it('defaults by instrument type and never uses a global two decimals', () => {
    expect(createPriceFormatter({ instrumentType: 'EQUITY_COMMON' }).precision).toBe(2)
    expect(createPriceFormatter({ instrumentType: 'CRYPTO_SPOT_PAIR' }).precision).toBe(4)
    expect(createPriceFormatter({ instrumentType: 'FX_SPOT_PAIR' }).precision).toBe(4)
  })

  it('raises the precision to the digits actually present, capped at 8', () => {
    expect(createPriceFormatter({ instrumentType: 'EQUITY_COMMON' }, ['0.0123']).precision).toBe(4)
    expect(
      createPriceFormatter({ instrumentType: 'CRYPTO_SPOT_PAIR' }, ['0.123456789012']).precision,
    ).toBe(8)
    expect(createPriceFormatter({ instrumentType: 'EQUITY_COMMON' }, ['10.50']).precision).toBe(2)
  })

  it('metadata decimals win, and minMove follows the precision unless given', () => {
    const config = createPriceFormatter({ instrumentType: 'EQUITY_COMMON', priceDecimals: 3 })
    expect(config).toEqual({ precision: 3, minMove: 0.001 })
    expect(createPriceFormatter({ instrumentType: 'EQUITY_COMMON', minMove: '0.05' }).minMove).toBe(
      0.05,
    )
  })

  it('formats a decimal string with the configured precision', () => {
    expect(formatPrice('187.2', { precision: 2, minMove: 0.01 })).toBe('187.20')
    expect(formatPrice('0.000123', { precision: 6, minMove: 1e-6 })).toBe('0.000123')
  })
})

describe('formatVolume (M5.97, M5.118)', () => {
  it.each([
    ['999', '999'],
    ['1500', '1.5K'],
    ['2100000', '2.1M'],
    ['3400000000', '3.4B'],
    ['0', '0'],
    ['1000000', '1M'],
  ])('%s -> %s', (value, expected) => {
    expect(formatVolume(value)).toBe(expected)
  })

  it('shows a missing volume as an em dash, never zero', () => {
    expect(formatVolume(null)).toBe('—')
  })
})

describe('candleBody (M5.117)', () => {
  it('is exactly close - open, not a percentage', () => {
    expect(candleBody('187.10', '187.25')).toBe('0.15')
    expect(candleBody('10', '9.5')).toBe('-0.5')
  })
})

describe('scaleModeAvailability (M5.62)', () => {
  it('disables the log scale, with a reason, when any price is not positive - without throwing', () => {
    const result = scaleModeAvailability('LOG', ['10', '0', '12'])
    expect(result.enabled).toBe(false)
    expect(result.reason).toMatch(/above zero/)
    expect(scaleModeAvailability('LOG', ['10', '-1']).enabled).toBe(false)
    expect(scaleModeAvailability('LOG', ['10', '12']).enabled).toBe(true)
  })

  it('needs a non-zero base for percentage and indexed scales; the price scale always works', () => {
    expect(scaleModeAvailability('PERCENT', ['0', '1']).enabled).toBe(false)
    expect(scaleModeAvailability('INDEXED', ['5', '6']).enabled).toBe(true)
    expect(scaleModeAvailability('PRICE', ['0', '-3']).enabled).toBe(true)
  })
})
