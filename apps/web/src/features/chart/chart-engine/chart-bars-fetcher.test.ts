import { describe, expect, it, vi } from 'vitest'
import type { MarketBar, MarketBarsResult } from '../../../services/market-data.service'
import { createFetchBars, requestParams } from './chart-bars-fetcher'
import type { BarsRequest } from './chart-session'

const NOW = Date.UTC(2026, 2, 4, 15, 30, 20) // a Wednesday, mid-bar

function request(over: Partial<BarsRequest> = {}): BarsRequest {
  return {
    identity: { instrumentId: 'i1', timeframe: '1m', session: 'REGULAR_ONLY' },
    window: null,
    signal: new AbortController().signal,
    ...over,
  }
}

function marketBar(second: number): MarketBar {
  return {
    startNs: `${second}000000000`,
    endNs: `${second + 60}000000000`,
    open: '10',
    high: '11',
    low: '9',
    close: '10.5',
    volume: '100',
    vwap: null,
    tradeCount: null,
    sessionKind: 'REGULAR',
    revision: 1,
    settlementState: 'FINAL',
    aggregationOrigin: 'PROVIDER',
  }
}

function result(over: Partial<MarketBarsResult> = {}): MarketBarsResult {
  return {
    instrumentId: 'i1',
    timeframeSeconds: 60,
    source: { providerId: 'alpaca', feedId: 'iex', quality: 'REAL_TIME' },
    unavailableReason: null,
    qualityChanged: false,
    fallbackReason: null,
    bars: [marketBar(1_700_000_000)],
    truncated: false,
    excludedUnknownSession: 0,
    coverage: { complete: true, covered: [], gaps: [] },
    ...over,
  }
}

describe('requestParams (M5.38, M4 bars API)', () => {
  it('asks for the per-timeframe default window ending at the next whole bar', () => {
    const { params } = requestParams(request(), NOW)
    expect(params).toMatchObject({
      instrumentId: 'i1',
      timeframeSeconds: 60,
      sessionPolicy: 'REGULAR_ONLY',
      end: '2026-03-04T15:31:00.000Z', // exclusive, so the forming 15:30 bar is included
      start: '2026-02-25T15:31:00.000Z', // 7 calendar days for 1m
    })
  })

  it('daily charts look back about five years', () => {
    const { params } = requestParams(
      request({ identity: { instrumentId: 'i1', timeframe: '1D', session: 'REGULAR_ONLY' } }),
      NOW,
    )
    expect(params.timeframeSeconds).toBe(86_400)
    expect(Date.parse(params.end) - Date.parse(params.start)).toBe(1825 * 86_400_000)
  })

  it('uses the history window exactly as the loader gave it', () => {
    const { params, start } = requestParams(
      request({
        window: { startNs: 1_700_000_000_000_000_000n, endNs: 1_700_100_000_000_000_000n },
      }),
      NOW,
    )
    expect(params.start).toBe(new Date(1_700_000_000_000).toISOString())
    expect(params.end).toBe(new Date(1_700_100_000_000).toISOString())
    expect(start).toBe(1_700_000_000_000_000_000n)
  })

  it('sends no provider, feed or URL: only instrument, timeframe, range and session', () => {
    const { params } = requestParams(request(), NOW)
    expect(Object.keys(params).sort()).toEqual([
      'end',
      'instrumentId',
      'sessionPolicy',
      'start',
      'timeframeSeconds',
    ])
  })
})

describe('createFetchBars', () => {
  it('turns market bars into canonical bars with exact strings and bigint times', async () => {
    const get = vi.fn().mockResolvedValue(result())
    const page = await createFetchBars({ get, now: () => NOW })(request())
    expect(get).toHaveBeenCalledOnce()
    expect(page.bars[0]).toMatchObject({
      startNs: 1_700_000_000_000_000_000n,
      close: '10.5',
      volume: '100',
    })
  })

  it('passes the abort signal through and reports the latest answer to the UI', async () => {
    const seen: MarketBarsResult[] = []
    const get = vi.fn().mockResolvedValue(result())
    const req = request()
    await createFetchBars({ get, now: () => NOW, onResult: (r) => seen.push(r) })(req)
    expect(get.mock.calls[0]?.[1]).toBe(req.signal)
    expect(seen).toHaveLength(1)
  })

  it('says older history is exhausted when there is no data, an empty page, or coverage starts inside', async () => {
    const fetcher = (r: MarketBarsResult) =>
      createFetchBars({ get: () => Promise.resolve(r), now: () => NOW })(request())
    expect(
      (await fetcher(result({ unavailableReason: 'NO_STORED_DATA', bars: [] })))
        .reachedCoverageStart,
    ).toBe(true)
    expect((await fetcher(result({ bars: [] }))).reachedCoverageStart).toBe(true)
    const startNs = String(BigInt(NOW) * 1_000_000n)
    const inside = result({
      coverage: { complete: true, covered: [{ startNs, endNs: startNs }], gaps: [] },
    })
    expect((await fetcher(inside)).reachedCoverageStart).toBe(true)
    const before = result({
      coverage: { complete: true, covered: [{ startNs: '1000', endNs: '2000' }], gaps: [] },
    })
    expect((await fetcher(before)).reachedCoverageStart).toBe(false)
    expect((await fetcher(result())).reachedCoverageStart).toBe(false)
  })

  it('lets a failed request propagate so the session can mark it retryable', async () => {
    const get = vi.fn().mockRejectedValue(new Error('network'))
    await expect(createFetchBars({ get, now: () => NOW })(request())).rejects.toThrow('network')
  })
})
