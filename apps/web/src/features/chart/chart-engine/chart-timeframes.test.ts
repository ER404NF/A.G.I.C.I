import { describe, expect, it } from 'vitest'
import {
  CHART_TIMEFRAMES,
  defaultHistoryWindowNs,
  defaultSessionMode,
  parseTimeframe,
  timeframeAvailability,
  TIMEFRAME_SECONDS,
  timeframeFromSeconds,
} from './chart-timeframes'

describe('timeframe model', () => {
  it('maps every timeframe to the seconds M4 uses and back', () => {
    expect(TIMEFRAME_SECONDS).toEqual({
      '1m': 60,
      '5m': 300,
      '15m': 900,
      '30m': 1800,
      '1h': 3600,
      '4h': 14400,
      '1D': 86400,
    })
    for (const timeframe of CHART_TIMEFRAMES) {
      expect(timeframeFromSeconds(TIMEFRAME_SECONDS[timeframe])).toBe(timeframe)
    }
    expect(timeframeFromSeconds(7)).toBeNull()
  })

  it('parses only known timeframes (no ad hoc string handling)', () => {
    expect(parseTimeframe('15m')).toBe('15m')
    expect(parseTimeframe('1M')).toBeNull()
    expect(parseTimeframe('')).toBeNull()
    expect(parseTimeframe(undefined)).toBeNull()
  })

  it('grows the default history window with the timeframe (UI default only)', () => {
    const windows = CHART_TIMEFRAMES.map((t) => defaultHistoryWindowNs(t))
    expect([...windows].sort((a, b) => (a < b ? -1 : 1))).toEqual(windows)
  })
})

describe('timeframeAvailability', () => {
  it('disables intraday timeframes beyond a source intraday limit, with a reason (M5.34-35)', () => {
    const yfinance = { intradayHistoryDays: 60 }
    const oneMinute = timeframeAvailability('1m', yfinance, 90)
    expect(oneMinute.enabled).toBe(false)
    expect(oneMinute.reason).toContain('1m history')
    expect(timeframeAvailability('1m', yfinance, 7).enabled).toBe(true)
    expect(timeframeAvailability('1D', yfinance, 1825).enabled).toBe(true) // daily is unaffected
  })

  it('enables everything when the source has no intraday limit', () => {
    for (const timeframe of CHART_TIMEFRAMES) {
      expect(timeframeAvailability(timeframe, { intradayHistoryDays: null }).enabled).toBe(true)
    }
  })

  it('uses the default window when no range is given', () => {
    expect(timeframeAvailability('4h', { intradayHistoryDays: 60 }).enabled).toBe(false) // 730 days
    expect(timeframeAvailability('1m', { intradayHistoryDays: 60 }).enabled).toBe(true) // 7 days
  })
})

describe('defaultSessionMode (M5.81)', () => {
  it.each([
    ['EQUITY_COMMON', 'REGULAR_ONLY'],
    ['ETF', 'REGULAR_ONLY'],
    ['CRYPTO_SPOT_PAIR', 'CONTINUOUS'],
    ['FX_REFERENCE_PAIR', 'REFERENCE_DAILY'],
    ['TREASURY_BILL', 'ALL_PROVIDER'],
  ])('%s -> %s', (type, mode) => {
    expect(defaultSessionMode(type)).toBe(mode)
  })
})
