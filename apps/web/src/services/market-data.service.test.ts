import { describe, expect, it } from 'vitest'
import { mockApi } from '../test/mock-api'
import {
  fetchChartFreshness,
  fetchMarketBars,
  fetchSourceHistoryLimits,
  toFreshness,
  toMarketBarsResult,
} from './market-data.service'

const response = {
  instrument_id: '00000000-0000-0000-0000-000000000001',
  timeframe_seconds: 60,
  source: { provider_id: 'alpaca', feed_id: 'iex', quality: 'FREE_EXCHANGE_LIMITED' },
  unavailable_reason: null,
  notice: null,
  requested_provider: 'alpaca',
  fallback_reason: null,
  quality_changed: false,
  coverage: {
    complete: false,
    covered: [['1700000040000000000', '1700000340000000000']],
    gaps: [
      {
        start_ns: '1700000100000000000',
        end_ns: '1700000160000000000',
        reason: 'WS_DISCONNECT',
        status: 'OPEN',
      },
    ],
  },
  truncated: false,
  excluded_unknown_session: 2,
  bars: [
    {
      bar_start_ns: '1700000040000000000',
      bar_end_ns: '1700000100000000000',
      open: '10.100000000000000000',
      high: '12',
      low: '9',
      close: '11',
      volume: '100',
      vwap: null,
      trade_count: null,
      session_kind: 'REGULAR',
      revision: 2,
      settlement_state: 'SETTLED_BY_POLICY',
      aggregation_origin: 'PROVIDER_NATIVE',
    },
  ],
}

describe('toMarketBarsResult', () => {
  it('keeps decimals and nanosecond timestamps as exact strings and missing values as null', () => {
    const result = toMarketBarsResult(response)
    const [bar] = result.bars
    expect(bar).toMatchObject({
      startNs: '1700000040000000000',
      open: '10.100000000000000000',
      vwap: null,
      tradeCount: null,
      revision: 2,
    })
    expect(typeof bar?.startNs).toBe('string')
  })

  it('carries the server-chosen source, its quality and coverage honesty', () => {
    const result = toMarketBarsResult(response)
    expect(result.source).toEqual({
      providerId: 'alpaca',
      feedId: 'iex',
      quality: 'FREE_EXCHANGE_LIMITED',
    })
    expect(result.coverage.complete).toBe(false)
    expect(result.coverage.covered).toEqual([
      { startNs: '1700000040000000000', endNs: '1700000340000000000' },
    ])
    expect(result.coverage.gaps[0]).toMatchObject({ reason: 'WS_DISCONNECT', status: 'OPEN' })
    expect(result.excludedUnknownSession).toBe(2)
  })

  it('does not substitute another source when the resolved one has no data', () => {
    const result = toMarketBarsResult({
      ...response,
      source: null,
      unavailable_reason: 'no 60s bars from alpaca are stored for this instrument yet',
      notice: null,
      bars: [],
    })
    expect(result.source).toBeNull()
    expect(result.bars).toEqual([])
    expect(result.unavailableReason).toContain('no 60s bars')
  })

  it('rejects a malformed coverage interval instead of guessing', () => {
    expect(() =>
      toMarketBarsResult({ ...response, coverage: { ...response.coverage, covered: [['1']] } }),
    ).toThrow('malformed coverage interval')
  })
})

const ID = '00000000-0000-0000-0000-000000000001'

describe('freshness of the newest value (05-B5)', () => {
  it('knows the seven server words and treats any other word as no data', () => {
    for (const word of ['LIVE', 'NEAR_LIVE', 'DELAYED', 'REFERENCE_DAILY', 'STALE', 'OFFLINE']) {
      expect(toFreshness(word)).toBe(word)
    }
    expect(toFreshness('UNKNOWN')).toBe('UNKNOWN')
    expect(toFreshness('GREAT')).toBe('UNKNOWN')
    expect(toFreshness('')).toBe('UNKNOWN')
  })

  it('asks the server for this one instrument and keeps what it answered', async () => {
    const calls = mockApi({
      'GET /api/v1/market-data/latest': {
        status: 200,
        body: {
          items: [
            {
              instrument_id: ID,
              source: { provider_id: 'alpaca', feed_id: 'iex', quality: 'FREE_EXCHANGE_LIMITED' },
              unavailable_reason: null,
              notice: null,
              freshness: 'NEAR_LIVE',
              age_seconds: 42.5,
              freshness_reason: 'market closed; current as of the last session',
              quote: null,
              trade: null,
              bar: null,
            },
          ],
        },
      },
    })
    const result = await fetchChartFreshness(ID)
    expect(new URL(calls[0]!.request.url).searchParams.getAll('instrument_ids')).toEqual([ID])
    expect(result).toEqual({
      freshness: 'NEAR_LIVE',
      ageSeconds: 42.5,
      reason: 'market closed; current as of the last session',
      source: { providerId: 'alpaca', feedId: 'iex', quality: 'FREE_EXCHANGE_LIMITED' },
    })
  })

  it('has no answer when the server returns nothing for the instrument, and no source when it has none', async () => {
    mockApi({ 'GET /api/v1/market-data/latest': { status: 200, body: { items: [] } } })
    expect(await fetchChartFreshness(ID)).toBeNull()
    mockApi({
      'GET /api/v1/market-data/latest': {
        status: 200,
        body: {
          items: [
            {
              instrument_id: ID,
              source: null,
              unavailable_reason: 'no source',
              notice: null,
              freshness: 'UNKNOWN',
              age_seconds: null,
              freshness_reason: 'no value has been received',
              quote: null,
              trade: null,
              bar: null,
            },
          ],
        },
      },
    })
    expect(await fetchChartFreshness(ID)).toMatchObject({ source: null, ageSeconds: null })
  })

  it('picks the answer for the instrument asked about, not whichever comes first', async () => {
    const item = (id: string, freshness: string) => ({
      instrument_id: id,
      source: null,
      unavailable_reason: null,
      notice: null,
      freshness,
      age_seconds: null,
      freshness_reason: id,
      quote: null,
      trade: null,
      bar: null,
    })
    mockApi({
      'GET /api/v1/market-data/latest': {
        status: 200,
        body: {
          items: [item('00000000-0000-0000-0000-0000000000ff', 'LIVE'), item(ID, 'STALE')],
        },
      },
    })
    expect(await fetchChartFreshness(ID)).toMatchObject({ freshness: 'STALE', reason: ID })
  })

  it('a failing server is an error, not a made-up freshness', async () => {
    mockApi({
      'GET /api/v1/market-data/latest': {
        status: 500,
        body: { error: { code: 'INTERNAL_ERROR', message: 'x' } },
      },
    })
    await expect(fetchChartFreshness(ID)).rejects.toMatchObject({
      error: { code: 'INTERNAL_ERROR' },
    })
  })
})

describe('what each source can provide (05-B5)', () => {
  it('maps each provider to its intraday history limit, null meaning no limit', async () => {
    const limits = (days: number | null) => ({
      coverage: 'x',
      max_live_symbols: null,
      history_start: null,
      historical_requests_per_minute: null,
      recent_history_restriction_minutes: null,
      intraday_history_days: days,
      max_candles_per_request: null,
      consolidated: false,
      official: false,
    })
    const rule = (provider_id: string, l: ReturnType<typeof limits> | null) => ({
      provider_id,
      quality: 'x',
      enabled: true,
      configured: true,
      allowed_purposes: [],
      allowed_deployment_modes: [],
      limits: l,
    })
    mockApi({
      'GET /api/v1/market-data/sources': {
        status: 200,
        body: {
          deployment_mode: 'PERSONAL',
          sources: [
            rule('yahoo_yfinance', limits(60)),
            rule('alpaca', limits(null)),
            rule('ecb', null),
          ],
        },
      },
    })
    const result = await fetchSourceHistoryLimits()
    expect(result.intradayDaysByProvider.get('yahoo_yfinance')).toBe(60)
    expect(result.intradayDaysByProvider.get('alpaca')).toBeNull()
    expect(result.intradayDaysByProvider.get('ecb')).toBeNull()
    expect(result.intradayDaysByProvider.has('unknown')).toBe(false)
  })
})

describe('which prices the chart asks for (05-B19, M5.228)', () => {
  it('asks for the stored series as it is: no adjustment parameter, no selector', async () => {
    const calls = mockApi({ 'GET /api/v1/market-data/bars': { status: 200, body: response } })
    await fetchMarketBars({
      instrumentId: ID,
      timeframeSeconds: 60,
      start: '2026-01-01T00:00:00Z',
      end: '2026-01-02T00:00:00Z',
    })
    const query = new URL(calls[0]!.request.url).searchParams
    const names = new Set<string>()
    query.forEach((_value, name) => names.add(name))
    expect(Array.from(names).sort()).toEqual([
      'end',
      'instrument_id',
      'session_policy',
      'start',
      'timeframe',
    ])
    expect(query.get('session_policy')).toBe('REGULAR_ONLY')
  })
})
