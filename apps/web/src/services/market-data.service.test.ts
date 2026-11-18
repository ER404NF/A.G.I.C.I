import { describe, expect, it } from 'vitest'
import { toMarketBarsResult } from './market-data.service'

const response = {
  instrument_id: '00000000-0000-0000-0000-000000000001',
  timeframe_seconds: 60,
  source: { provider_id: 'alpaca', feed_id: 'iex', quality: 'FREE_EXCHANGE_LIMITED' },
  unavailable_reason: null,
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
