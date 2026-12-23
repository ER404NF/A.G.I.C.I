import { describe, expect, it } from 'vitest'
import { bar } from '../test/chart.fixtures'
import {
  businessDayOf,
  ChartTimeIndex,
  epochNsToChartSeconds,
  exchangeZoneFor,
  formatAxisTick,
  formatChartTime,
  parseEpochNs,
  resolveDisplayZone,
} from './chart-time'

const utc = (iso: string): number => Date.parse(iso) / 1000

describe('epochNsToChartSeconds', () => {
  it('converts nanoseconds to Unix SECONDS, not milliseconds (M5.24)', () => {
    expect(epochNsToChartSeconds(1_700_000_040_123_456_789n)).toBe(1_700_000_040)
  })

  it('parses a server nanosecond string without going through Number', () => {
    expect(parseEpochNs('1700000040123456789')).toBe(1_700_000_040_123_456_789n)
    expect(() => parseEpochNs('1.5')).toThrow(RangeError)
  })
})

describe('display time zone (labels only, coordinates stay UTC)', () => {
  it('resolves EXCHANGE / LOCAL / UTC', () => {
    expect(resolveDisplayZone({ mode: 'EXCHANGE', exchangeZone: 'America/New_York' })).toBe(
      'America/New_York',
    )
    expect(resolveDisplayZone({ mode: 'EXCHANGE', exchangeZone: null })).toBe('UTC') // never a guess
    expect(resolveDisplayZone({ mode: 'UTC', exchangeZone: 'Europe/Istanbul' })).toBe('UTC')
    expect(resolveDisplayZone({ mode: 'LOCAL', exchangeZone: null, localZone: 'Asia/Tokyo' })).toBe(
      'Asia/Tokyo',
    )
  })

  it('maps venues to their exchange zone; crypto is UTC', () => {
    expect(exchangeZoneFor('XNAS', 'EQUITY_COMMON')).toBe('America/New_York')
    expect(exchangeZoneFor('XIST', 'EQUITY_COMMON')).toBe('Europe/Istanbul')
    expect(exchangeZoneFor(null, 'CRYPTO_SPOT_PAIR')).toBe('UTC')
    expect(exchangeZoneFor('ZZZZ', 'EQUITY_COMMON')).toBeNull()
  })

  it('shows the correct New York time across the DST changes (no one-hour error, M5.165)', () => {
    const ny = 'America/New_York'
    // regular open: 09:30 New York = 14:30Z in winter, 13:30Z in summer
    expect(formatChartTime(utc('2026-01-15T14:30:00Z'), ny, 'time')).toBe('09:30')
    expect(formatChartTime(utc('2026-07-15T13:30:00Z'), ny, 'time')).toBe('09:30')
    // spring forward 2026-03-08 (02:00 EST -> 03:00 EDT): 13:30Z is 09:30 EDT
    expect(formatChartTime(utc('2026-03-08T13:30:00Z'), ny, 'time')).toBe('09:30')
    // the day before it is still EST: 14:30Z
    expect(formatChartTime(utc('2026-03-07T14:30:00Z'), ny, 'time')).toBe('09:30')
  })

  it('shows Istanbul (constant UTC+3) and UTC', () => {
    expect(formatChartTime(utc('2026-07-15T07:00:00Z'), 'Europe/Istanbul', 'time')).toBe('10:00')
    expect(formatChartTime(utc('2026-01-15T07:00:00Z'), 'Europe/Istanbul', 'time')).toBe('10:00')
    expect(formatChartTime(utc('2026-01-15T07:00:00Z'), 'UTC', 'time')).toBe('07:00')
  })

  it('the fall-back hour is two DIFFERENT coordinates with the same wall-clock label', () => {
    // 2026-11-01: 01:30 happens twice in New York (05:30Z EDT, then 06:30Z EST)
    const first = utc('2026-11-01T05:30:00Z')
    const second = utc('2026-11-01T06:30:00Z')
    expect(first).not.toBe(second) // coordinates never collide because they are UTC
    expect(formatChartTime(first, 'America/New_York', 'time')).toBe('01:30')
    expect(formatChartTime(second, 'America/New_York', 'time')).toBe('01:30')
    const index = new ChartTimeIndex()
    index.add(bar(0, { startNs: BigInt(first) * 1_000_000_000n }))
    index.add(bar(0, { startNs: BigInt(second) * 1_000_000_000n }))
    expect(index.size).toBe(2)
  })

  it('formats a date and a business day in the given zone', () => {
    // 2026-01-16 03:30Z is still the 15th in New York
    expect(formatChartTime(utc('2026-01-16T03:30:00Z'), 'America/New_York', 'date')).toBe(
      '15/01/2026',
    )
    expect(businessDayOf(utc('2026-01-16T03:30:00Z'), 'America/New_York')).toBe('2026-01-15')
    expect(businessDayOf(utc('2026-01-16T03:30:00Z'), 'Europe/Istanbul')).toBe('2026-01-16')
  })
})

describe('ChartTimeIndex', () => {
  it('resolves a chart coordinate back to canonical identity and revision (M5.30)', () => {
    const index = new ChartTimeIndex()
    const first = bar(3, { revision: 2 })
    index.add(first)
    const found = index.lookup(epochNsToChartSeconds(first.startNs))
    expect(found).toEqual({
      canonicalStartNs: first.startNs,
      chartSeconds: epochNsToChartSeconds(first.startNs),
      revision: 2,
    })
    expect(index.lookup(1)).toBeUndefined()
  })

  it('keeps the newest revision of a bar', () => {
    const index = new ChartTimeIndex()
    index.add(bar(0, { revision: 3 }))
    index.add(bar(0, { revision: 1 }))
    expect(index.lookup(epochNsToChartSeconds(bar(0).startNs))?.revision).toBe(3)
  })

  it('refuses two different bars on the same coordinate instead of drawing one quietly', () => {
    const index = new ChartTimeIndex()
    const a = bar(0)
    index.add(a)
    expect(() => index.add({ ...a, startNs: a.startNs + 1n })).toThrow(RangeError) // same second
  })
})

describe('formatAxisTick', () => {
  it('names the day for daily bars, whatever the zone makes of their start', () => {
    expect(formatAxisTick(utc('2026-03-09T00:00:00Z'), 'UTC', true)).toBe('9 Mar')
    expect(formatAxisTick(utc('2026-03-09T00:00:00Z'), 'Europe/Istanbul', true)).toBe('9 Mar')
  })

  it('shows the time inside a day and the date where a day begins', () => {
    expect(formatAxisTick(utc('2026-03-09T14:30:00Z'), 'UTC', false)).toBe('14:30')
    expect(formatAxisTick(utc('2026-03-09T00:00:00Z'), 'UTC', false)).toBe('9 Mar')
    expect(formatAxisTick(utc('2026-03-09T00:00:00Z'), 'Europe/Istanbul', false)).toBe('03:00')
  })
})
