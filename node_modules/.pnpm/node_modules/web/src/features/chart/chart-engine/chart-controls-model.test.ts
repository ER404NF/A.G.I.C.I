import { describe, expect, it } from 'vitest'
import {
  SCALE_MODES,
  allScaleAvailability,
  effectiveSessionMode,
  sessionControlFor,
  usableScaleMode,
} from './chart-controls-model'

describe('session control (M5.81-M5.83)', () => {
  it.each(['EQUITY_COMMON', 'EQUITY_PREFERRED', 'ETF'])(
    '%s offers regular or extended hours',
    (type) => {
      expect(sessionControlFor(type)).toEqual({
        kind: 'CHOICE',
        modes: ['REGULAR_ONLY', 'EXTENDED'],
      })
    },
  )

  it('crypto is continuous and offers no choice', () => {
    expect(sessionControlFor('CRYPTO_SPOT_PAIR')).toEqual({ kind: 'FIXED', mode: 'CONTINUOUS' })
  })

  it.each(['FX_REFERENCE_PAIR', 'TREASURY_BILL', 'TREASURY_NOTE', 'TREASURY_BOND'])(
    '%s is a dated observation series with a fixed daily session',
    (type) => {
      expect(sessionControlFor(type)).toEqual({ kind: 'FIXED', mode: 'REFERENCE_DAILY' })
    },
  )

  it('another kind shows what the source provides and offers no invented extended mode', () => {
    expect(sessionControlFor('WARRANT')).toEqual({ kind: 'FIXED', mode: 'ALL_PROVIDER' })
  })

  it('a stored preference counts only when the market offers it', () => {
    expect(effectiveSessionMode('EQUITY_COMMON', 'EXTENDED')).toBe('EXTENDED')
    expect(effectiveSessionMode('EQUITY_COMMON', 'REGULAR_ONLY')).toBe('REGULAR_ONLY')
    expect(effectiveSessionMode('EQUITY_COMMON', 'CONTINUOUS')).toBe('REGULAR_ONLY')
    expect(effectiveSessionMode('CRYPTO_SPOT_PAIR', 'EXTENDED')).toBe('CONTINUOUS')
    expect(effectiveSessionMode('FX_REFERENCE_PAIR', 'REGULAR_ONLY')).toBe('REFERENCE_DAILY')
  })
})

describe('scale availability (M5.62)', () => {
  it('lists the four modes in the order the controls show them', () => {
    expect(SCALE_MODES).toEqual(['PRICE', 'LOG', 'PERCENT', 'INDEXED'])
  })

  it('every mode is available for ordinary positive prices', () => {
    const all = allScaleAvailability(['10', '11.5', '9.25'])
    for (const mode of SCALE_MODES) expect(all[mode]).toEqual({ enabled: true, reason: null })
  })

  it('a zero or negative price disables log with its reason and keeps the others', () => {
    for (const bad of ['0', '-1']) {
      const all = allScaleAvailability(['10', bad])
      expect(all.LOG.enabled).toBe(false)
      expect(all.LOG.reason).toBe('A logarithmic scale needs every price to be above zero.')
      expect(all.PRICE.enabled).toBe(true)
    }
  })

  it('a zero price disables the percentage modes', () => {
    const all = allScaleAvailability(['0', '5'])
    expect(all.PERCENT.enabled).toBe(false)
    expect(all.INDEXED.reason).toBe('A percentage scale needs a non-zero base price.')
  })

  it('no prices at all leaves every mode available (nothing contradicts them)', () => {
    expect(allScaleAvailability([]).LOG.enabled).toBe(true)
  })

  it('a mode that became unavailable falls back to the price scale', () => {
    const all = allScaleAvailability(['0'])
    expect(usableScaleMode('LOG', all)).toBe('PRICE')
    expect(usableScaleMode('PERCENT', all)).toBe('PRICE')
    expect(usableScaleMode('PRICE', all)).toBe('PRICE')
    expect(usableScaleMode('LOG', allScaleAvailability(['3']))).toBe('LOG')
  })
})
