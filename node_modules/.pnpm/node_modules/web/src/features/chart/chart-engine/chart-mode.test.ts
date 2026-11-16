import { describe, expect, it } from 'vitest'
import {
  chartModeFor,
  referenceLegend,
  referenceToLinePoints,
  toolbarLayoutFor,
} from './chart-mode'

describe('chart mode', () => {
  it('gives reference instruments a line chart and market instruments candlesticks', () => {
    expect(chartModeFor('FX_REFERENCE_PAIR')).toBe('REFERENCE_LINE')
    expect(chartModeFor('TREASURY_BILL')).toBe('REFERENCE_LINE')
    expect(chartModeFor('EQUITY_COMMON')).toBe('MARKET_CANDLE')
    expect(chartModeFor('CRYPTO_SPOT_PAIR')).toBe('MARKET_CANDLE')
  })

  it('a reference chart has no volume pane, no session control and no candle timeframes', () => {
    expect(toolbarLayoutFor('REFERENCE_LINE')).toMatchObject({
      seriesKind: 'line',
      showVolumePane: false,
      showSessionControl: false,
      showTimeframeSelector: false,
      sessionModes: ['REFERENCE_DAILY'],
    })
    expect(toolbarLayoutFor('MARKET_CANDLE')).toMatchObject({
      seriesKind: 'candlestick',
      showVolumePane: true,
      showSessionControl: true,
    })
  })
})

describe('referenceToLinePoints', () => {
  it('keeps the observation DATE and leaves unpublished days absent (no zero, no forward fill)', () => {
    const points = referenceToLinePoints([
      { date: '2026-09-09', value: '1.1723' },
      { date: '2026-09-08', value: '1.1701' },
      { date: '2026-09-10', value: null }, // a holiday: nothing published
    ])
    expect(points).toEqual([
      { time: '2026-09-08', value: 1.1701 },
      { time: '2026-09-09', value: 1.1723 },
    ])
  })

  it('rejects a date that is not a plain observation date', () => {
    expect(() => referenceToLinePoints([{ date: '2026-09-09T00:00:00Z', value: '1' }])).toThrow(
      RangeError,
    )
  })
})

describe('referenceLegend', () => {
  it('shows date, value and the provenance line (M5.122)', () => {
    expect(referenceLegend({ date: '2026-09-09', value: '1.1723' }, 'ECB reference rate')).toEqual({
      primary: '2026-09-09 · 1.1723',
      secondary: 'ECB reference rate',
    })
    expect(referenceLegend({ date: '2026-09-10', value: null }, 'ECB reference rate').primary).toBe(
      '2026-09-10 · no value published',
    )
  })
})
