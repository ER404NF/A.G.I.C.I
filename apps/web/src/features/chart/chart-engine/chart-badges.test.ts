import { describe, expect, it } from 'vitest'
import type { MarketBarsResult } from '../../../services/market-data.service'
import {
  chartBanner,
  freshnessChip,
  lifecycleBadge,
  realGapCount,
  sourceBadge,
  timeframeChoices,
} from './chart-badges'
import { CHART_TIMEFRAMES } from './chart-timeframes'

const gap = (reason: string, status = 'OPEN') => ({ reason, status })

function result(over: Partial<MarketBarsResult> = {}): MarketBarsResult {
  return {
    instrumentId: 'i1',
    timeframeSeconds: 60,
    source: { providerId: 'alpaca', feedId: 'iex', quality: 'FREE_EXCHANGE_LIMITED' },
    unavailableReason: null,
    qualityChanged: false,
    fallbackReason: null,
    bars: [],
    truncated: false,
    excludedUnknownSession: 0,
    coverage: { complete: true, covered: [], gaps: [] },
    ...over,
  }
}

const input = (over: Record<string, unknown> = {}) => ({
  result: result(),
  barCount: 10,
  loading: false,
  failed: false,
  instrumentStatus: 'ACTIVE',
  ...over,
})

describe('which gaps are worth saying (M5.127)', () => {
  it('an overnight or weekend closure and "nothing traded" are not data gaps', () => {
    expect(realGapCount([gap('MARKET_CLOSED'), gap('NO_TRADES_EXPECTED')])).toBe(0)
  })

  it('a missing piece of data counts, whatever the reason, until it is resolved', () => {
    const reasons = ['SOURCE_MISSING', 'WS_DISCONNECT', 'SEQUENCE_GAP', 'REST_MISSING_BUCKET']
    expect(realGapCount(reasons.map((r) => gap(r)))).toBe(4)
    expect(realGapCount([gap('PROVIDER_LIMITATION'), gap('RATE_LIMITED'), gap('UNKNOWN')])).toBe(3)
    expect(realGapCount([gap('WS_DISCONNECT', 'RESOLVED')])).toBe(0)
    expect(realGapCount([gap('WS_DISCONNECT', 'REPAIRING')])).toBe(1)
    expect(realGapCount([gap('WS_DISCONNECT', 'UNRESOLVABLE')])).toBe(1)
  })
})

describe('source badge (M5.54)', () => {
  it('names the source precisely and says what its data is', () => {
    expect(sourceBadge({ providerId: 'alpaca', feedId: 'iex', quality: 'x' })).toEqual({
      headline: 'IEX via Alpaca',
      details: 'Free IEX feed; not consolidated U.S. SIP coverage.',
    })
    expect(
      sourceBadge({ providerId: 'yahoo_yfinance', feedId: '', quality: 'x' })?.headline,
    ).toMatch(/delayed\/unofficial/)
  })

  it('shows nothing when the server named no source, and the raw id for one it does not know', () => {
    expect(sourceBadge(null)).toBeNull()
    expect(sourceBadge({ providerId: 'new_vendor', feedId: '', quality: 'x' })?.headline).toBe(
      'new_vendor',
    )
  })
})

describe('freshness chip', () => {
  it('writes the server freshness with the source named, and keeps the reason for a tooltip', () => {
    const chip = freshnessChip({
      freshness: 'LIVE',
      ageSeconds: 3,
      reason: 'recent event on a healthy connection',
      source: { providerId: 'alpaca', feedId: 'iex', quality: 'x' },
    })
    expect(chip).toEqual({ text: 'LIVE · IEX', reason: 'recent event on a healthy connection' })
  })

  it('offline is not market closed, and stale and unknown are not dressed as live', () => {
    const base = { ageSeconds: null, reason: 'r', source: null }
    expect(freshnessChip({ ...base, freshness: 'OFFLINE' }, '09:30')?.text).toBe(
      'OFFLINE · last update 09:30',
    )
    expect(freshnessChip({ ...base, freshness: 'UNKNOWN' })?.text).toBe('NO DATA')
    expect(freshnessChip({ ...base, freshness: 'REFERENCE_DAILY' })?.text).toMatch(/^REFERENCE/)
    expect(freshnessChip({ ...base, freshness: 'STALE' })?.text).toMatch(/^STALE/)
  })

  it('has no chip before the server has answered', () => {
    expect(freshnessChip(null)).toBeNull()
  })
})

describe('lifecycle badge (M5.115)', () => {
  it('an active instrument has none; anything else is said in words', () => {
    expect(lifecycleBadge(null)).toBeNull()
    expect(lifecycleBadge('ACTIVE')).toBeNull()
    expect(lifecycleBadge('DELISTED')).toEqual({ text: 'Not active · delisted' })
    expect(lifecycleBadge('TEMPORARILY_SUSPENDED')).toEqual({
      text: 'Not active · temporarily suspended',
    })
  })
})

describe('banner above the chart', () => {
  it('says nothing while loading, before an answer, and when all is well', () => {
    expect(chartBanner(input({ loading: true, instrumentStatus: 'DELISTED' }))).toBeNull()
    expect(chartBanner(input({ result: null }))).toBeNull()
    expect(chartBanner(input())).toBeNull()
  })

  it.each([
    ['TOKEN_REJECTED', 0, 'OPEN_SETUP', true],
    ['LIMIT_REACHED', 0, 'RETRY', true],
    ['NO_CONNECTION', 0, 'RETRY', true],
    ['SOURCE_ERROR', 10, 'RETRY', false],
    ['MARKET_CLOSED', 10, null, false],
    ['NO_CANDLES', 0, null, true],
    ['SOMETHING_NEW', 0, null, true],
  ])(
    'says the provider notice %s with %i candles, before any guess',
    (code, barCount, action, blocking) => {
      const banner = chartBanner(
        input({
          result: result({
            source: barCount === 0 ? null : result().source,
            unavailableReason: barCount === 0 ? 'the source is not configured' : null,
            notice: { code, message: 'server words' },
          }),
          barCount,
        }),
      )
      expect(banner).toEqual({ code: 'PROVIDER_NOTICE', message: 'server words', action, blocking })
    },
  )

  it('a missing source offers the data sources page', () => {
    const banner = chartBanner(
      input({ result: result({ source: null, unavailableReason: 'x' }), barCount: 0 }),
    )
    expect(banner).toMatchObject({ code: 'NO_MARKET_DATA_SOURCE', action: 'VIEW_DATA_SOURCES' })
  })

  it('a source that needs credentials says so', () => {
    const banner = chartBanner(
      input({
        result: result({ source: null, unavailableReason: 'the source is not configured' }),
        barCount: 0,
      }),
    )
    expect(banner?.code).toBe('SOURCE_NOT_CONFIGURED')
  })

  it('a source that does not answer offers retry', () => {
    const banner = chartBanner(input({ barCount: 0, failed: true }))
    expect(banner).toMatchObject({ code: 'SOURCE_UNAVAILABLE', action: 'RETRY' })
  })

  it('a request that failed outright is a source that does not answer, even with no result', () => {
    expect(chartBanner(input({ result: null, barCount: 0, failed: true }))).toMatchObject({
      code: 'SOURCE_UNAVAILABLE',
      action: 'RETRY',
    })
    expect(chartBanner(input({ result: null, barCount: 0, failed: false }))).toBeNull()
  })

  it('"no history for this range" is the status line sentence, not a second banner', () => {
    expect(chartBanner(input({ barCount: 0 }))).toBeNull()
  })

  it('an instrument whose status is not known yet gets no inactive banner', () => {
    expect(chartBanner(input({ instrumentStatus: null }))).toBeNull()
  })

  it('an inactive instrument is a banner over a usable chart', () => {
    expect(chartBanner(input({ instrumentStatus: 'DELISTED' }))).toMatchObject({
      code: 'INSTRUMENT_INACTIVE',
      blocking: false,
    })
  })

  it('a real gap is reported by count; a closed market is not', () => {
    const gaps = (list: { reason: string; status: string }[]) =>
      result({
        coverage: {
          complete: false,
          covered: [],
          gaps: list.map((g) => ({ ...g, startNs: '0', endNs: '1' })),
        },
      })
    expect(
      chartBanner(input({ result: gaps([gap('MARKET_CLOSED'), gap('NO_TRADES_EXPECTED')]) })),
    ).toBeNull()
    expect(
      chartBanner(input({ result: gaps([gap('WS_DISCONNECT'), gap('MARKET_CLOSED')]) }))?.message,
    ).toBe('Data gap: 1 missing interval')
    expect(
      chartBanner(input({ result: gaps([gap('WS_DISCONNECT'), gap('SOURCE_MISSING')]) }))?.message,
    ).toBe('Data gap: 2 missing intervals')
  })

  it('while older history loads it says so over the usable chart', () => {
    expect(chartBanner(input({ backfillRunning: true }))).toMatchObject({
      code: 'BACKFILL_RUNNING',
      blocking: false,
    })
  })
})

describe('timeframe choices (M5.35)', () => {
  it('with no known limit every timeframe is offered', () => {
    for (const limit of [null, undefined]) {
      const all = timeframeChoices(CHART_TIMEFRAMES, limit)
      expect(Object.values(all).every((c) => c.enabled)).toBe(true)
    }
  })

  it('a source that keeps 60 days of intraday history cannot fill the longer intraday windows', () => {
    const all = timeframeChoices(CHART_TIMEFRAMES, 60)
    expect(all['1m'].enabled).toBe(true)
    expect(all['5m'].enabled).toBe(true)
    for (const tf of ['15m', '30m', '1h', '4h'] as const) {
      expect(all[tf].enabled).toBe(false)
      expect(all[tf].reason).toContain(tf)
    }
    expect(all['1D']).toEqual({ enabled: true, reason: null }) // daily history is not intraday
  })
})
