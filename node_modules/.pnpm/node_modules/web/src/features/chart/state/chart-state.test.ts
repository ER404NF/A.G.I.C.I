import { beforeEach, describe, expect, it } from 'vitest'
import {
  CHART_PREFERENCES_KEY,
  clearChartPreferences,
  loadChartPreferencesRaw,
  saveChartPreferencesRaw,
} from '../../../lib/ui-preferences'
import {
  assetClassOf,
  DEFAULT_CHART_PREFERENCES,
  loadChartPreferences,
  parseChartPreferences,
  rememberTimeframe,
  resolveTimeframe,
  updateChartPreferences,
} from './chart-preferences'
import { buildChartQuery, parseChartQuery } from './chart-route-state'
import { MAX_REMEMBERED_VIEWPORTS, ViewportMemory } from './chart-viewport-memory'

beforeEach(() => clearChartPreferences())

describe('parseChartPreferences', () => {
  it('defaults to 15m, price scale, regular session, volume on, exchange time (M5.78-79)', () => {
    expect(parseChartPreferences(null)).toEqual(DEFAULT_CHART_PREFERENCES)
    expect(parseChartPreferences('nonsense')).toEqual(DEFAULT_CHART_PREFERENCES)
    expect(parseChartPreferences({ version: 2 })).toEqual(DEFAULT_CHART_PREFERENCES)
  })

  it('accepts a valid blob and repairs bad fields without discarding good ones', () => {
    const parsed = parseChartPreferences({
      version: 1,
      defaultTimeframe: '1h',
      scaleMode: 'BOGUS',
      sessionMode: 'EXTENDED',
      showVolume: 'yes',
      displayTimezone: 'UTC',
      lastTimeframeByClass: { EQUITY: '5m', CRYPTO: 'nope', EXTRA: '1m' },
      injected: 'ignored',
    })
    expect(parsed).toEqual({
      version: 1,
      defaultTimeframe: '1h',
      scaleMode: 'PRICE',
      sessionMode: 'EXTENDED',
      showVolume: true,
      displayTimezone: 'UTC',
      lastTimeframeByClass: { EQUITY: '5m' },
    })
    expect(parsed).not.toHaveProperty('injected')
  })
})

describe('storage round trip (only through the audited module)', () => {
  it('saves and loads under the spec key', () => {
    updateChartPreferences({ scaleMode: 'LOG', showVolume: false })
    expect(loadChartPreferencesRaw()).not.toBeNull()
    expect(CHART_PREFERENCES_KEY).toBe('tp.chart.preferences.v1')
    expect(loadChartPreferences()).toMatchObject({ scaleMode: 'LOG', showVolume: false })
  })

  it('survives corrupt stored JSON', () => {
    saveChartPreferencesRaw('{oops') // a string, not the object the schema needs
    expect(loadChartPreferences()).toEqual(DEFAULT_CHART_PREFERENCES)
  })

  it('stores only the known choice fields: no market values', () => {
    updateChartPreferences({ defaultTimeframe: '5m' })
    const stored = loadChartPreferencesRaw() as Record<string, unknown>
    expect(Object.keys(stored).sort()).toEqual([
      'defaultTimeframe',
      'displayTimezone',
      'lastTimeframeByClass',
      'scaleMode',
      'sessionMode',
      'showVolume',
      'version',
    ])
  })
})

describe('timeframe hierarchy (M5.78)', () => {
  it('route beats the last timeframe for the class, which beats the default', () => {
    rememberTimeframe('EQUITY', '5m')
    const preferences = loadChartPreferences()
    expect(resolveTimeframe('1h', 'EQUITY', preferences)).toBe('1h')
    expect(resolveTimeframe(null, 'EQUITY', preferences)).toBe('5m')
    expect(resolveTimeframe(null, 'CRYPTO', preferences)).toBe('15m') // nothing remembered
  })

  it('reference series are daily unless the route says otherwise', () => {
    expect(resolveTimeframe(null, 'REFERENCE', DEFAULT_CHART_PREFERENCES)).toBe('1D')
  })

  it('classifies instrument types', () => {
    expect(assetClassOf('EQUITY_COMMON')).toBe('EQUITY')
    expect(assetClassOf('ETF')).toBe('EQUITY')
    expect(assetClassOf('CRYPTO_SPOT_PAIR')).toBe('CRYPTO')
    expect(assetClassOf('FX_REFERENCE_PAIR')).toBe('REFERENCE')
    expect(assetClassOf('TREASURY_BILL')).toBe('REFERENCE')
  })
})

describe('route query state (M5.77)', () => {
  it('reads timeframe, session and scale', () => {
    expect(parseChartQuery('?tf=15m&session=regular&scale=normal')).toEqual({
      timeframe: '15m',
      session: 'REGULAR_ONLY',
      scale: 'PRICE',
    })
    expect(parseChartQuery(new URLSearchParams('tf=1D&session=extended&scale=log'))).toEqual({
      timeframe: '1D',
      session: 'EXTENDED',
      scale: 'LOG',
    })
  })

  it('ignores unknown or malformed values instead of trusting them', () => {
    expect(parseChartQuery('?tf=7m&session=hacked&scale=')).toEqual({
      timeframe: null,
      session: null,
      scale: null,
    })
    expect(parseChartQuery('')).toEqual({ timeframe: null, session: null, scale: null })
  })

  it('writes only explicit choices and round-trips', () => {
    expect(buildChartQuery({})).toBe('')
    const query = buildChartQuery({ timeframe: '5m', session: 'EXTENDED', scale: 'PERCENT' })
    expect(query).toBe('?tf=5m&session=extended&scale=percent')
    expect(parseChartQuery(query)).toEqual({
      timeframe: '5m',
      session: 'EXTENDED',
      scale: 'PERCENT',
    })
  })

  it('never carries a viewport', () => {
    expect(buildChartQuery({ timeframe: '5m' })).not.toMatch(/range|from|to|viewport/)
  })
})

describe('ViewportMemory (M5.80)', () => {
  const view = { fromSeconds: 100, toSeconds: 200, followLive: false }

  it('restores AAPL after visiting NVDA, per timeframe and session', () => {
    const memory = new ViewportMemory()
    memory.remember('AAPL', '15m', 'REGULAR_ONLY', view)
    memory.remember('NVDA', '15m', 'REGULAR_ONLY', { ...view, fromSeconds: 1 })
    expect(memory.recall('AAPL', '15m', 'REGULAR_ONLY')).toEqual(view)
    expect(memory.recall('AAPL', '1h', 'REGULAR_ONLY')).toBeNull()
    expect(memory.recall('AAPL', '15m', 'EXTENDED')).toBeNull()
  })

  it('is bounded: the least recently used viewport is dropped', () => {
    const memory = new ViewportMemory(3)
    for (const id of ['A', 'B', 'C']) memory.remember(id, '1m', 'S', view)
    memory.recall('A', '1m', 'S') // A is now the most recently used
    memory.remember('D', '1m', 'S', view)
    expect(memory.size).toBe(3)
    expect(memory.recall('B', '1m', 'S')).toBeNull()
    expect(memory.recall('A', '1m', 'S')).toEqual(view)
    expect(MAX_REMEMBERED_VIEWPORTS).toBeGreaterThan(3)
  })

  it('clear() forgets everything (sign-out)', () => {
    const memory = new ViewportMemory()
    memory.remember('AAPL', '15m', 'S', view)
    memory.clear()
    expect(memory.recall('AAPL', '15m', 'S')).toBeNull()
  })
})
