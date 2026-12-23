import { describe, expect, it } from 'vitest'
import type { MarketEvent } from '../../../api/market-socket'
import { belongsToChart, liveBarFromEvent, liveNotice, wantsLive } from './chart-live'

function event(
  over: Partial<MarketEvent['payload']> = {},
  top: Partial<MarketEvent> = {},
): MarketEvent {
  return {
    type: 'bar',
    instrument_id: 'i1',
    provider_id: 'alpaca',
    feed_id: 'iex',
    quality: 'FREE_EXCHANGE_LIMITED',
    event_time_ns: '1700000040000000000',
    payload: {
      timeframe_seconds: 60,
      bar_start_ns: '1700000040000000000',
      open: '10.10',
      high: '12',
      low: '9.5',
      close: '11.25',
      volume: '1500',
      vwap: null,
      trade_count: 12,
      revision: 2,
      settlement_state: 'SETTLED_BY_POLICY',
      session_kind: 'REGULAR',
      ...over,
    },
    ...top,
  }
}

const target = { instrumentId: 'i1', timeframeSeconds: 60, sessionMode: 'REGULAR_ONLY' } as const

describe('live bar from a socket event (M5.70)', () => {
  it('keeps the decimals as the exact strings and the time as an exact bigint', () => {
    expect(liveBarFromEvent(event())).toEqual({
      startNs: 1_700_000_040_000_000_000n,
      endNs: 1_700_000_100_000_000_000n,
      open: '10.10',
      high: '12',
      low: '9.5',
      close: '11.25',
      volume: '1500',
      revision: 2,
      settlementState: 'SETTLED_BY_POLICY',
      buildId: null,
    })
  })

  it('a missing volume stays missing, never zero', () => {
    expect(liveBarFromEvent(event({ volume: null }))?.volume).toBeNull()
  })

  it('takes the bar length from the event, not from an assumption', () => {
    const bar = liveBarFromEvent(event({ timeframe_seconds: 300 }))
    expect(bar!.endNs - bar!.startNs).toBe(300_000_000_000n)
  })

  it('a bar with no settlement state is provisional, not final', () => {
    expect(liveBarFromEvent(event({ settlement_state: null }))?.settlementState).toBe('PROVISIONAL')
  })

  it.each([
    ['a quote', event({}, { type: 'quote' })],
    ['a non-numeric price', event({ close: 'abc' })],
    ['a missing price', event({ open: null })],
    ['a numeric price', event({ high: 12 })],
    ['a malformed volume', event({ volume: '1e3' })],
    ['a negative start', event({ bar_start_ns: '-5' })],
    ['a start that is not a number', event({ bar_start_ns: 'soon' })],
    ['a missing start', event({ bar_start_ns: null })],
    ['a zero-length bar', event({ timeframe_seconds: 0 })],
    ['a fractional bar length', event({ timeframe_seconds: 1.5 })],
    ['a non-integer revision', event({ revision: 1.5 })],
    ['a negative revision', event({ revision: -1 })],
    ['a missing revision', event({ revision: null })],
  ])('drops %s whole', (_name, bad) => {
    expect(liveBarFromEvent(bad)).toBeNull()
  })
})

describe('does the event belong on this chart (ACC 87, 93)', () => {
  it('this instrument, this timeframe, a session it shows', () => {
    expect(belongsToChart(event(), target)).toBe(true)
  })

  it('another instrument never enters the chart', () => {
    expect(belongsToChart(event({}, { instrument_id: 'i2' }), target)).toBe(false)
  })

  it('a 1m update cannot enter a 15m series, or the other way round', () => {
    expect(belongsToChart(event(), { ...target, timeframeSeconds: 900 })).toBe(false)
    expect(belongsToChart(event({ timeframe_seconds: 900 }), target)).toBe(false)
  })

  it('only bars count; a quote or a trade is not a candle', () => {
    expect(belongsToChart(event({}, { type: 'quote' }), target)).toBe(false)
    expect(belongsToChart(event({}, { type: 'trade' }), target)).toBe(false)
  })

  it('applies the same session filter as the stored bars', () => {
    const kinds = (
      mode:
        | (typeof target)['sessionMode']
        | 'EXTENDED'
        | 'CONTINUOUS'
        | 'ALL_PROVIDER'
        | 'REFERENCE_DAILY',
    ) =>
      [
        'REGULAR',
        'PREMARKET',
        'AFTERMARKET',
        'OVERNIGHT',
        'CONTINUOUS_24_7',
        'DAILY_REFERENCE',
        'UNKNOWN',
      ].filter((kind) =>
        belongsToChart(event({ session_kind: kind }), { ...target, sessionMode: mode }),
      )
    expect(kinds('REGULAR_ONLY')).toEqual(['REGULAR', 'CONTINUOUS_24_7'])
    expect(kinds('EXTENDED')).toEqual(['REGULAR', 'PREMARKET', 'AFTERMARKET', 'CONTINUOUS_24_7'])
    expect(kinds('CONTINUOUS')).toEqual(['CONTINUOUS_24_7'])
    expect(kinds('REFERENCE_DAILY')).toEqual(['DAILY_REFERENCE'])
    expect(kinds('ALL_PROVIDER')).toHaveLength(7)
  })

  it('a bar with no session is excluded wherever a session is required, kept for all-provider', () => {
    const noSession = event({ session_kind: null })
    expect(belongsToChart(noSession, target)).toBe(false)
    expect(belongsToChart(noSession, { ...target, sessionMode: 'EXTENDED' })).toBe(false)
    expect(belongsToChart(noSession, { ...target, sessionMode: 'ALL_PROVIDER' })).toBe(true)
  })
})

describe('live only for an instrument that trades (ACC 90)', () => {
  it('active, or not known yet, wants live; anything else does not', () => {
    expect(wantsLive('ACTIVE')).toBe(true)
    expect(wantsLive(null)).toBe(true)
    expect(wantsLive('DELISTED')).toBe(false)
    expect(wantsLive('SUSPENDED')).toBe(false)
  })
})

describe('what the live feed says about itself', () => {
  const ok = {
    wanted: true,
    timeframeSeconds: 60,
    outcome: undefined,
    status: 'open' as const,
  }

  it('says nothing while the feed works', () => {
    expect(liveNotice(ok)).toBeNull()
    expect(
      liveNotice({
        ...ok,
        outcome: { status: 'accepted', provider_id: 'alpaca', feed_id: 'iex', quality: 'x' },
      }),
    ).toBeNull()
    expect(liveNotice({ ...ok, status: 'connecting' })).toBeNull()
  })

  it('an inactive instrument says live is off', () => {
    expect(liveNotice({ ...ok, wanted: false })?.text).toBe(
      'Live updates are off: this instrument is not active.',
    )
  })

  it('a longer timeframe says its bars are stored ones', () => {
    const notice = liveNotice({ ...ok, timeframeSeconds: 900 })
    expect(notice?.text).toBe(
      'Live updates arrive on the 1m chart. This timeframe shows stored data.',
    )
    expect(notice?.badge).toBe('Stored data · live on 1m')
    expect(liveNotice({ ...ok, wanted: false })?.badge).toBeUndefined()
    // a source whose data is not kept never says "stored"
    const kept = liveNotice({ ...ok, timeframeSeconds: 900, stored: false })
    expect(kept?.badge).toBe('Live on 1m')
    expect(kept?.text).not.toMatch(/stored/i)
  })

  it('a refused subscription gives the server reason', () => {
    expect(
      liveNotice({ ...ok, outcome: { status: 'rejected', reason: 'SOURCE_BUDGET_EXHAUSTED' } })
        ?.text,
    ).toBe('Live updates are unavailable: SOURCE_BUDGET_EXHAUSTED')
  })

  it('a reconnect says the bars stay', () => {
    expect(liveNotice({ ...ok, status: 'reconnecting' })?.text).toBe(
      'Live feed reconnecting. The history already loaded stays on screen.',
    )
  })

  it('the most specific reason wins: inactive, then timeframe, then refusal, then reconnect', () => {
    const everything = {
      wanted: false,
      timeframeSeconds: 900,
      outcome: { status: 'rejected' as const, reason: 'x' },
      status: 'reconnecting' as const,
    }
    expect(liveNotice(everything)?.text).toMatch(/not active/)
    expect(liveNotice({ ...everything, wanted: true })?.text).toMatch(/1m chart/)
    expect(liveNotice({ ...everything, wanted: true, timeframeSeconds: 60 })?.text).toMatch(
      /unavailable/,
    )
  })
})
