import { describe, expect, it } from 'vitest'
import {
  addExact,
  compareExact,
  divExact,
  formatExact,
  isZero,
  mulExact,
  parseExact,
  roundExact,
  subExact,
} from '../../lib/exact-decimal'
import {
  computeExtension,
  computeRetracement,
  DEFAULT_EXTENSION_RATIOS,
  DEFAULT_RETRACEMENT_RATIOS,
  defaultLevels,
  effectiveEndpoints,
  extensionPrice,
  levelLabel,
  levelZone,
  logRetracementPrice,
  MAX_LEVELS,
  resolveFibMode,
  retracementPrice,
  validateLevels,
} from './drawing-fib'
import { barCountBetween, elapsed, priceRange, rangeVolume } from './drawing-range'

describe('exact decimal arithmetic', () => {
  it('adds, subtracts and multiplies without floating point noise', () => {
    expect(formatExact(addExact(parseExact('0.1'), parseExact('0.2')))).toBe('0.3')
    expect(formatExact(subExact(parseExact('187.25'), parseExact('187.10')))).toBe('0.15')
    expect(formatExact(mulExact(parseExact('0.618'), parseExact('100.5')))).toBe('62.109')
    expect(formatExact(mulExact(parseExact('-2.5'), parseExact('4')))).toBe('-10')
  })

  it('formats canonically and never shows negative zero', () => {
    expect(formatExact(parseExact('2.500'))).toBe('2.5')
    expect(formatExact(parseExact('3.000'))).toBe('3')
    expect(formatExact(parseExact('-0.000'))).toBe('0')
    expect(formatExact(parseExact('-0.05'))).toBe('-0.05')
  })

  it('divides with an explicit scale, rounding half away from zero, and refuses zero', () => {
    expect(formatExact(divExact(parseExact('1'), parseExact('3'), 6))).toBe('0.333333')
    expect(formatExact(divExact(parseExact('2'), parseExact('3'), 6))).toBe('0.666667')
    expect(formatExact(divExact(parseExact('-2'), parseExact('3'), 2))).toBe('-0.67')
    expect(() => divExact(parseExact('1'), parseExact('0'), 4)).toThrow(RangeError)
  })

  it('rounds, compares and rejects non-decimals', () => {
    expect(formatExact(roundExact(parseExact('1.2345'), 2))).toBe('1.23')
    expect(formatExact(roundExact(parseExact('1.235'), 2))).toBe('1.24')
    expect(formatExact(roundExact(parseExact('-1.235'), 2))).toBe('-1.24')
    expect(compareExact(parseExact('1.50'), parseExact('1.5'))).toBe(0)
    expect(compareExact(parseExact('-1'), parseExact('0.001'))).toBe(-1)
    expect(isZero(parseExact('0.000'))).toBe(true)
    expect(() => parseExact('1e5')).toThrow(RangeError)
  })
})

describe('Fibonacci retracement (M7.29-M7.35)', () => {
  it('P(r) = P0 + r (P1 - P0): r=0 is P0 and r=1 is P1', () => {
    expect(retracementPrice('100', '200', '0')).toBe('100')
    expect(retracementPrice('100', '200', '1')).toBe('200')
    expect(retracementPrice('100', '200', '0.5')).toBe('150')
    expect(retracementPrice('100', '200', '0.618')).toBe('161.8')
    expect(retracementPrice('187.25', '150.5', '0.382')).toBe('173.2115')
  })

  it('supports levels below 0 and above 1 and a falling move', () => {
    expect(retracementPrice('100', '200', '-0.5')).toBe('50')
    expect(retracementPrice('100', '200', '1.618')).toBe('261.8')
    expect(retracementPrice('200', '100', '0.25')).toBe('175')
  })

  it('classifies levels as internal, at an anchor, external or extension', () => {
    expect([
      levelZone('0'),
      levelZone('1'),
      levelZone('0.5'),
      levelZone('1.618'),
      levelZone('-0.272'),
    ]).toEqual(['AT_ANCHOR', 'AT_ANCHOR', 'INTERNAL', 'EXTERNAL', 'EXTENSION'])
    expect(levelZone('1.0')).toBe('AT_ANCHOR')
  })

  it('reverse swaps the EFFECTIVE endpoints and never the stored anchors', () => {
    const anchors = { p0: '100', p1: '200' }
    expect(effectiveEndpoints(anchors, true)).toEqual({ p0: '200', p1: '100' })
    expect(anchors).toEqual({ p0: '100', p1: '200' })
    const forward = computeRetracement({
      p0: '100',
      p1: '200',
      reverse: false,
      mode: 'LINEAR',
      levels: defaultLevels(['0.25']),
    })
    const reversed = computeRetracement({
      p0: '100',
      p1: '200',
      reverse: true,
      mode: 'LINEAR',
      levels: defaultLevels(['0.25']),
    })
    expect(forward[0]?.price).toBe('125')
    expect(reversed[0]?.price).toBe('175')
  })

  it('has the project default level sets (not claimed as TradingView presets)', () => {
    expect(DEFAULT_RETRACEMENT_RATIOS).toEqual([
      '0',
      '0.236',
      '0.382',
      '0.5',
      '0.618',
      '0.786',
      '1',
    ])
    expect(DEFAULT_EXTENSION_RATIOS).toEqual(['0', '0.618', '1', '1.272', '1.618', '2', '2.618'])
    const computed = computeRetracement({
      p0: '10',
      p1: '20',
      reverse: false,
      mode: 'LINEAR',
      levels: defaultLevels(DEFAULT_RETRACEMENT_RATIOS),
    })
    expect(computed.map((c) => c.price)).toEqual([
      '10',
      '12.36',
      '13.82',
      '15',
      '16.18',
      '17.86',
      '20',
    ])
    expect(computed.map((c) => c.index)).toEqual([0, 1, 2, 3, 4, 5, 6]) // the FIB_LEVEL_n identity
  })

  it('allows duplicate, negative and >1 ratios but at most 24 valid levels', () => {
    expect(validateLevels(defaultLevels(['0.5', '0.5', '-0.5', '3']))).toBeNull()
    expect(validateLevels([])).toMatch(/at least one/)
    expect(validateLevels(defaultLevels(Array(MAX_LEVELS + 1).fill('0.5')))).toMatch(/at most 24/)
    expect(validateLevels(defaultLevels(['abc']))).toMatch(/not a decimal/)
    expect(validateLevels(defaultLevels(['NaN']))).toMatch(/not a decimal/)
    expect(validateLevels(defaultLevels(['Infinity']))).toMatch(/not a decimal/)
    expect(validateLevels(defaultLevels(['1000.1']))).toMatch(/-1000 to 1000/)
    expect(validateLevels([{ ...defaultLevels(['1'])[0]!, lineWidth: 0 }])).toMatch(/line width/)
    expect(validateLevels([{ ...defaultLevels(['1'])[0]!, colorToken: '' }])).toMatch(/color/)
    expect(validateLevels([{ ...defaultLevels(['1'])[0]!, label: 'x'.repeat(41) }])).toMatch(/40/)
  })
})

describe('log-scale Fibonacci (M7.38-M7.39)', () => {
  it('interpolates in ln(price) for positive prices', () => {
    const middle = Number(logRetracementPrice('100', '400', '0.5'))
    expect(middle).toBeCloseTo(200, 9) // the geometric mean, not the linear 250
    expect(Number(logRetracementPrice('100', '400', '0'))).toBeCloseTo(100, 9)
    expect(Number(logRetracementPrice('100', '400', '1'))).toBeCloseTo(400, 9)
  })

  it('rejects log mode for non-positive prices instead of returning nonsense', () => {
    expect(() => logRetracementPrice('0', '100', '0.5')).toThrow(RangeError)
    expect(() => logRetracementPrice('100', '-5', '0.5')).toThrow(RangeError)
  })

  it('resolves AUTO from the chart scale, independently of the persisted choice', () => {
    expect(resolveFibMode('AUTO', true)).toBe('LOG')
    expect(resolveFibMode('AUTO', false)).toBe('LINEAR')
    expect(resolveFibMode('LINEAR', true)).toBe('LINEAR')
    expect(resolveFibMode('LOG', false)).toBe('LOG')
    const linear = computeRetracement({
      p0: '100',
      p1: '400',
      reverse: false,
      mode: 'LINEAR',
      levels: defaultLevels(['0.5']),
    })
    const log = computeRetracement({
      p0: '100',
      p1: '400',
      reverse: false,
      mode: 'LOG',
      levels: defaultLevels(['0.5']),
    })
    expect(linear[0]?.price).toBe('250')
    expect(Number(log[0]?.price)).toBeCloseTo(200, 9)
  })
})

describe('Fibonacci extension (M7.40-M7.42)', () => {
  it('P(r) = P2 + r (P1 - P0): r=1 is the retracement end plus the original move', () => {
    expect(extensionPrice('100', '200', '150', '0')).toBe('150')
    expect(extensionPrice('100', '200', '150', '1')).toBe('250')
    expect(extensionPrice('100', '200', '150', '1.618')).toBe('311.8')
    expect(extensionPrice('200', '100', '150', '1')).toBe('50') // a falling move projects down
  })

  it('supports a negative ratio and a ratio of 0.618 by hand (M7.122 items 59, 61)', () => {
    // 0.618 * (200 - 100) = 61.8 above P2 = 150
    expect(extensionPrice('100', '200', '150', '0.618')).toBe('211.8')
    // -0.5 * 100 = -50 below P2
    expect(extensionPrice('100', '200', '150', '-0.5')).toBe('100')
    // a falling first move projects down by the same rule
    expect(extensionPrice('200', '100', '150', '-0.5')).toBe('200')
  })

  it('custom extension levels keep their own ratios, hidden flag and order (M7.122 item 65)', () => {
    const levels = [
      { ...defaultLevels(['2'])[0]!, visible: true },
      { ...defaultLevels(['0.5'])[0]!, visible: false },
      { ...defaultLevels(['-0.5'])[0]!, visible: true },
    ]
    const computed = computeExtension('100', '200', '150', levels)
    expect(computed.map((c) => [c.ratio, c.price, c.visible])).toEqual([
      ['2', '350', true],
      ['0.5', '200', false],
      ['-0.5', '100', true],
    ])
  })

  it('has no log mode: the extension signature takes no mode, so log cannot be asked for (M7.122 item 68)', () => {
    // M7.42: the exact 3-point log formula is not public; computeExtension is linear only
    expect(computeExtension.length).toBe(4)
    expect(() => computeExtension('0', '-5', '1', defaultLevels(['1']))).not.toThrow()
  })

  it('computes the default extension set', () => {
    const levels = computeExtension('100', '200', '150', defaultLevels(DEFAULT_EXTENSION_RATIOS))
    expect(levels.map((l) => l.price)).toEqual([
      '150',
      '211.8',
      '250',
      '277.2',
      '311.8',
      '350',
      '411.8',
    ])
  })
})

describe('level labels (M7.33, M7.71)', () => {
  const level = defaultLevels(['0.618'])[0]!
  const computed = computeRetracement({
    p0: '100',
    p1: '200.123',
    reverse: false,
    mode: 'LINEAR',
    levels: [level],
  })[0]!

  it('shows ratio, percent and a price rounded for DISPLAY only', () => {
    const options = { showRatio: true, showPercent: true, showPrice: true, pricePrecision: 2 }
    expect(levelLabel(level, computed, options)).toBe('0.618 61.8% 161.88')
    expect(computed.price).toBe('161.876014') // the exact value is untouched
    expect(levelLabel(level, computed, { ...options, showRatio: false, showPercent: false })).toBe(
      '161.88',
    )
    expect(
      levelLabel(level, computed, {
        ...options,
        pricePrecision: 0,
        showRatio: false,
        showPercent: false,
      }),
    ).toBe('162')
  })

  it('custom text replaces the computed label', () => {
    expect(
      levelLabel({ ...level, label: 'golden' }, computed, {
        showRatio: true,
        showPercent: false,
        showPrice: false,
        pricePrecision: 2,
      }),
    ).toBe('golden')
  })
})

describe('range tools (M7.26-M7.28)', () => {
  it('keeps the sign, computes percent exactly and guards a zero base', () => {
    expect(priceRange('100', '125')).toEqual({ delta: '25', percent: '25', ticks: null })
    expect(priceRange('125', '100')).toEqual({ delta: '-25', percent: '-20', ticks: null }) // negative, not absolute
    expect(priceRange('0', '5').percent).toBeNull()
    expect(priceRange('3', '4').percent).toBe('33.333333')
  })

  it('counts ticks only when the tick size is known and non-zero', () => {
    expect(priceRange('100', '100.25', '0.05').ticks).toBe('5')
    expect(priceRange('100', '100.25', '0').ticks).toBeNull()
    expect(priceRange('100', '100.25', null).ticks).toBeNull()
  })

  it('reports elapsed wall-clock time and a signed bar count on the real bar sequence', () => {
    const s = 1_000_000_000n
    expect(elapsed(0n, 90_061n * s).text).toBe('1d 1h 1m 1s')
    expect(elapsed(90_061n * s, 0n)).toEqual({ negative: true, text: '-1d 1h 1m 1s' })
    expect(elapsed(5n * s, 5n * s).text).toBe('0s')
    // a weekend gap: bars at 0,60,120, then 3 days later 259320,259380
    const bars = [0n, 60n, 120n, 259_320n, 259_380n].map((v) => v * s)
    expect(barCountBetween(0n, 259_380n * s, bars)).toBe(4) // 4 steps, not 4,323 minutes
    expect(barCountBetween(259_380n * s, 0n, bars)).toBe(-4)
    expect(barCountBetween(60n * s, 120n * s, bars)).toBe(1)
  })

  it('keeps Friday-to-Monday wall time distinct from trading-bar count (M7.124 item 91)', () => {
    const ns = (iso: string): bigint => BigInt(Date.parse(iso)) * 1_000_000n
    const friday = ns('2026-11-06T16:00:00Z')
    const monday = ns('2026-11-09T16:00:00Z')
    const bars = [
      friday,
      ns('2026-11-06T16:15:00Z'),
      ns('2026-11-06T16:30:00Z'),
      ns('2026-11-09T15:45:00Z'),
      monday,
    ]
    expect(elapsed(friday, monday).text).toBe('3d')
    expect(barCountBetween(friday, monday, bars)).toBe(4)
  })

  it('preserves sign when range anchors are reversed (M7.124 item 95)', () => {
    const s = 1_000_000_000n
    const bars = [0n, 60n, 120n, 180n].map((value) => value * s)
    expect(priceRange('125', '100')).toMatchObject({ delta: '-25', percent: '-20' })
    expect(elapsed(180n * s, 0n)).toEqual({ negative: true, text: '-3m' })
    expect(barCountBetween(180n * s, 0n, bars)).toBe(-3)
  })

  it('reports volume only for complete coverage and complete bars', () => {
    const bars = [
      { startNs: 1n, volume: '100' },
      { startNs: 2n, volume: '250.5' },
      { startNs: 3n, volume: '50' },
    ]
    expect(rangeVolume(bars, 1n, 3n, true)).toEqual({ status: 'COMPLETE', total: '400.5' })
    expect(rangeVolume(bars, 3n, 1n, true)).toEqual({ status: 'COMPLETE', total: '400.5' }) // either order
    expect(rangeVolume(bars, 1n, 3n, false)).toMatchObject({ status: 'UNAVAILABLE' })
    const partial = [...bars.slice(0, 2), { startNs: 3n, volume: null }]
    expect(rangeVolume(partial, 1n, 3n, true)).toEqual({
      status: 'UNAVAILABLE',
      reason: 'Volume: unavailable / incomplete',
    })
    expect(rangeVolume(partial, 1n, 2n, true)).toEqual({ status: 'COMPLETE', total: '350.5' }) // the null bar is outside
  })
})
