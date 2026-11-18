import type { AiChartContext } from './chart-context'

// Suggested questions (M10.50): fixed text chosen by what is on screen, never generated, never a
// call to action to trade. A suggestion is offered only if the assistant's tools can ground it today:
// "What changed in the latest filing?" and the bullish/bearish evidence prompts are in the spec's list
// but are not offered, because filing comparison and an evidence search do not exist yet (ADR-0057).

export const EXPLAIN_CHART = 'Explain this chart'
export const COMPARE_INDICATORS = 'Compare current RSI/MACD with price action'
export const VERIFIED_EVENTS = "Summarize today's verified events"

export function suggestedPrompts(chart: AiChartContext | null): readonly string[] {
  return chart ? [EXPLAIN_CHART, COMPARE_INDICATORS, VERIFIED_EVENTS] : [VERIFIED_EVENTS]
}
