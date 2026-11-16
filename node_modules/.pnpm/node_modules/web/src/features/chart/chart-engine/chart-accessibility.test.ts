import { describe, expect, it } from 'vitest'
import {
  chartAriaLabel,
  chartSummary,
  describeBar,
  keyboardIntent,
  LiveAnnouncer,
  MIN_LIVE_ANNOUNCE_MS,
  moveFocusIndex,
} from './chart-accessibility'

const format = { precision: 2, minMove: 0.01 }
const utc = (iso: string): number => Date.parse(iso) / 1000

describe('chartAriaLabel / chartSummary', () => {
  it('labels the region with symbol, kind and timeframe (M5.89)', () => {
    expect(chartAriaLabel('AAPL', '15m')).toBe('AAPL candlestick chart, 15 minute')
    expect(chartAriaLabel('AAPL', '1D')).toBe('AAPL candlestick chart, daily')
  })

  it('summarises the loaded range, latest close, source and gaps in the display zone (M5.200)', () => {
    const summary = chartSummary({
      symbol: 'AAPL',
      timeframe: '15m',
      firstChartSeconds: utc('2026-01-15T14:30:00Z'),
      lastChartSeconds: utc('2026-01-16T20:45:00Z'),
      latestClose: '187.2',
      priceFormat: format,
      zone: 'America/New_York',
      sourceHeadline: 'IEX via Alpaca',
      knownGapCount: 2,
    })
    expect(summary).toContain('AAPL, 15 minute chart.')
    expect(summary).toContain('15/01/2026, 09:30') // New York, not UTC
    expect(summary).toContain('Latest close 187.20.')
    expect(summary).toContain('Source: IEX via Alpaca.')
    expect(summary).toContain('Known data gaps: 2.')
  })

  it('says so when nothing is loaded or the close is unknown', () => {
    const empty = chartSummary({
      symbol: 'AAPL',
      timeframe: '1m',
      firstChartSeconds: null,
      lastChartSeconds: null,
      latestClose: null,
      priceFormat: format,
      zone: 'UTC',
      sourceHeadline: 'IEX via Alpaca',
      knownGapCount: 0,
    })
    expect(empty).toContain('No data is loaded.')
  })
})

describe('keyboardIntent (M5.90)', () => {
  it.each([
    ['ArrowLeft', { type: 'move', delta: -1 }],
    ['ArrowRight', { type: 'move', delta: 1 }],
    ['PageUp', { type: 'page', direction: -1 }],
    ['PageDown', { type: 'page', direction: 1 }],
    ['Home', { type: 'first' }],
    ['End', { type: 'last' }],
    ['+', { type: 'zoom', direction: 'in' }],
    ['-', { type: 'zoom', direction: 'out' }],
    ['Enter', { type: 'read' }],
    [' ', { type: 'read' }],
  ])('%j', (key, intent) => {
    expect(keyboardIntent({ key })).toEqual(intent)
  })

  it('leaves Tab, unrelated keys and every browser/OS shortcut alone', () => {
    expect(keyboardIntent({ key: 'Tab' })).toBeNull()
    expect(keyboardIntent({ key: 'a' })).toBeNull()
    expect(keyboardIntent({ key: '+', ctrlKey: true })).toBeNull() // browser zoom
    expect(keyboardIntent({ key: 'ArrowLeft', altKey: true })).toBeNull() // browser back
    expect(keyboardIntent({ key: 'Home', metaKey: true })).toBeNull()
  })
})

describe('moveFocusIndex', () => {
  it('moves, pages and jumps within the loaded bars, clamped at both ends', () => {
    expect(moveFocusIndex(5, { type: 'move', delta: 1 }, 100)).toBe(6)
    expect(moveFocusIndex(0, { type: 'move', delta: -1 }, 100)).toBe(0)
    expect(moveFocusIndex(95, { type: 'page', direction: 1 }, 100)).toBe(99)
    expect(moveFocusIndex(50, { type: 'page', direction: -1 }, 100)).toBe(40)
    expect(moveFocusIndex(50, { type: 'first' }, 100)).toBe(0)
    expect(moveFocusIndex(50, { type: 'last' }, 100)).toBe(99)
    expect(moveFocusIndex(3, { type: 'move', delta: 1 }, 0)).toBe(0)
  })
})

describe('LiveAnnouncer (M5.199)', () => {
  it('always speaks what the user just did', () => {
    expect(new LiveAnnouncer().shouldAnnounce('user')).toBe(true)
  })

  it('does not read streaming updates by default', () => {
    expect(new LiveAnnouncer().shouldAnnounce('live')).toBe(false)
  })

  it('when the user opts in, spaces live announcements out', () => {
    let clock = 0
    const announcer = new LiveAnnouncer(() => clock)
    announcer.liveUpdatesEnabled = true
    expect(announcer.shouldAnnounce('live')).toBe(true)
    clock = MIN_LIVE_ANNOUNCE_MS - 1
    expect(announcer.shouldAnnounce('live')).toBe(false)
    clock = MIN_LIVE_ANNOUNCE_MS
    expect(announcer.shouldAnnounce('live')).toBe(true)
  })
})

describe('describeBar', () => {
  it('reads OHLC with the instrument precision and says when volume is not reported', () => {
    const text = describeBar(
      { open: '10', high: '12.5', low: '9', close: '11', volume: null },
      utc('2026-01-15T14:30:00Z'),
      'UTC',
      format,
    )
    expect(text).toContain('open 10.00, high 12.50, low 9.00, close 11.00')
    expect(text).toContain('volume not reported')
  })
})
