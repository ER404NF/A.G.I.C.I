import { describe, expect, it } from 'vitest'
import {
  chartDataStatus,
  classifyUnavailableReason,
  freshnessBadge,
  providerLabel,
  shouldShowRevisionNote,
  sourceDetails,
  sourceHeadline,
  type ChartDataStatusInput,
} from './chart-status'

describe('source labels', () => {
  it('names the source precisely and never dresses unofficial data as exchange data', () => {
    expect(sourceHeadline('alpaca', 'iex')).toBe('IEX via Alpaca')
    expect(sourceDetails('alpaca', 'iex')).toBe(
      'Free IEX feed; not consolidated U.S. SIP coverage.',
    )
    expect(sourceHeadline('yahoo_yfinance', null)).toBe(
      'Yahoo Finance research data · delayed/unofficial',
    )
    expect(sourceDetails('yahoo_yfinance', null)).toMatch(/not official Borsa Istanbul/)
    expect(sourceHeadline('ecb', null)).toBe('ECB reference rate')
    expect(sourceDetails('ecb', null)).toMatch(/not tradable quotes/)
  })

  it('has a short label per provider and falls back to the raw id', () => {
    expect(providerLabel('alpaca', 'iex')).toBe('IEX')
    expect(providerLabel('coinbase_exchange', null)).toBe('Coinbase')
    expect(providerLabel('yahoo_yfinance', null)).toBe('Yahoo')
    expect(providerLabel('mystery', null)).toBe('mystery')
  })
})

describe('freshnessBadge (same text as the backend label)', () => {
  it.each([
    ['LIVE', 'IEX', null, 'LIVE · IEX'],
    ['LIVE', 'Coinbase', null, 'LIVE · Coinbase'],
    ['DELAYED', 'Yahoo', null, 'DELAYED · Yahoo'],
    ['REFERENCE_DAILY', 'ECB', null, 'REFERENCE · ECB'],
    ['NEAR_LIVE', 'IEX', null, 'NEAR LIVE · IEX'],
    ['STALE', 'IEX', '14:31', 'STALE · IEX · last update 14:31'],
    ['OFFLINE', 'IEX', '14:31', 'OFFLINE · last update 14:31'],
    ['OFFLINE', 'IEX', null, 'OFFLINE'],
    ['UNKNOWN', 'IEX', null, 'NO DATA'],
  ] as const)('%s %s', (freshness, label, last, expected) => {
    expect(freshnessBadge(freshness, label, last)).toBe(expected)
  })
})

const ready: ChartDataStatusInput = {
  hasSource: true,
  unavailableReason: null,
  barCount: 500,
  backfillRunning: false,
  knownGapCount: 0,
  instrumentActive: true,
  sourceReachable: true,
}

describe('classifyUnavailableReason (phrases the backend uses today)', () => {
  it('recognises a missing configuration and a source with nothing stored', () => {
    expect(classifyUnavailableReason('Alpaca is not configured')).toBe('SOURCE_NOT_CONFIGURED')
    expect(
      classifyUnavailableReason('no 60s bars from alpaca are stored for this instrument yet'),
    ).toBe('NO_HISTORY_FOR_RANGE')
  })

  it('falls back to the generic no-source copy for anything else, never a raw server string', () => {
    expect(classifyUnavailableReason('no zero-budget source is defined for X')).toBe(
      'NO_MARKET_DATA_SOURCE',
    )
    expect(classifyUnavailableReason(null)).toBe('NO_MARKET_DATA_SOURCE')
  })
})

describe('chartDataStatus', () => {
  it('says exactly what is wrong with no source, with the right action (M5.111)', () => {
    const status = chartDataStatus({ ...ready, hasSource: false, barCount: 0 })
    expect(status).toMatchObject({
      code: 'NO_MARKET_DATA_SOURCE',
      message: 'No chart data source is configured for this instrument.',
      action: 'VIEW_DATA_SOURCES',
      blocking: true,
    })
    expect(status.message).not.toMatch(/something went wrong/i)
  })

  it('a configured source with no credentials points to the data sources', () => {
    const status = chartDataStatus({
      ...ready,
      hasSource: false,
      barCount: 0,
      unavailableReason: 'Alpaca is not configured',
    })
    expect(status.code).toBe('SOURCE_NOT_CONFIGURED')
  })

  it('shows a skeleton for a first load with a backfill running, then plain empty/unreachable copy', () => {
    expect(chartDataStatus({ ...ready, barCount: 0, backfillRunning: true })).toMatchObject({
      code: 'BACKFILL_RUNNING',
      blocking: true,
    })
    expect(chartDataStatus({ ...ready, barCount: 0, sourceReachable: false }).code).toBe(
      'SOURCE_UNAVAILABLE',
    )
    expect(chartDataStatus({ ...ready, barCount: 0 }).code).toBe('NO_HISTORY_FOR_RANGE')
  })

  it('never covers a usable chart: older backfill and gaps are non-blocking banners (M5.109)', () => {
    const loading = chartDataStatus({ ...ready, backfillRunning: true })
    expect(loading).toMatchObject({ code: 'BACKFILL_RUNNING', blocking: false })
    const gaps = chartDataStatus({ ...ready, knownGapCount: 3 })
    expect(gaps).toMatchObject({
      code: 'KNOWN_GAPS',
      message: 'Data gap: 3 missing intervals',
      blocking: false,
    })
    expect(chartDataStatus({ ...ready, knownGapCount: 1 }).message).toBe(
      'Data gap: 1 missing interval',
    )
  })

  it('an inactive instrument with stored history still charts, with a lifecycle note', () => {
    expect(chartDataStatus({ ...ready, instrumentActive: false })).toMatchObject({
      code: 'INSTRUMENT_INACTIVE',
      blocking: false,
    })
  })

  it('is READY with nothing to say when everything is fine', () => {
    expect(chartDataStatus(ready)).toMatchObject({ code: 'READY', message: '' })
  })
})

describe('shouldShowRevisionNote (M5.114)', () => {
  it('stays silent for normal live updates and notes a settled historical bar being revised', () => {
    expect(shouldShowRevisionNote('update-last', 'PROVISIONAL')).toBe(false)
    expect(shouldShowRevisionNote('append', 'PROVISIONAL')).toBe(false)
    expect(shouldShowRevisionNote('update-historical', 'SETTLED_BY_POLICY')).toBe(true)
    expect(shouldShowRevisionNote('update-historical', 'PROVISIONAL')).toBe(false)
  })
})
