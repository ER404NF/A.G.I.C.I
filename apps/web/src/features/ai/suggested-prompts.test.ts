import { describe, expect, it } from 'vitest'
import type { AiChartContext } from './chart-context'
import {
  COMPARE_INDICATORS,
  EXPLAIN_CHART,
  VERIFIED_EVENTS,
  suggestedPrompts,
} from './suggested-prompts'

const CHART: AiChartContext = {
  instrumentId: '00000000-0000-0000-0000-000000000001',
  symbol: 'AAPL',
  timeframeLabel: '15m',
  timeframeSeconds: 900,
  visibleFrom: '2026-03-01T00:00:00.000Z',
  visibleTo: '2026-03-31T00:00:00.000Z',
  sessionMode: 'REGULAR_ONLY',
  scaleMode: 'PRICE',
}

describe('suggestedPrompts', () => {
  it('offers the chart questions only when a chart is open', () => {
    expect(suggestedPrompts(CHART)).toEqual([EXPLAIN_CHART, COMPARE_INDICATORS, VERIFIED_EVENTS])
    expect(suggestedPrompts(null)).toEqual([VERIFIED_EVENTS])
  })

  it('uses the spec wording', () => {
    expect(EXPLAIN_CHART).toBe('Explain this chart')
    expect(COMPARE_INDICATORS).toBe('Compare current RSI/MACD with price action')
    expect(VERIFIED_EVENTS).toBe("Summarize today's verified events")
  })

  it('never suggests a trade, a winner or a prediction', () => {
    const all = [...suggestedPrompts(CHART), ...suggestedPrompts(null)].join(' ').toLowerCase()
    for (const word of [
      'buy',
      'sell',
      'winner',
      'best trade',
      'guarantee',
      'predict',
      'should i',
    ]) {
      expect(all).not.toContain(word)
    }
  })

  it('does not offer what no tool can ground yet', () => {
    const all = suggestedPrompts(CHART).join(' ').toLowerCase()
    expect(all).not.toContain('latest filing')
    expect(all).not.toContain('bullish')
  })

  it('does not depend on which chart is open', () => {
    expect(suggestedPrompts({ ...CHART, symbol: 'MSFT', timeframeLabel: '1D' })).toEqual(
      suggestedPrompts(CHART),
    )
  })
})
