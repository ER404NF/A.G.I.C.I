// M6.129, M6.167-M6.168: the Add Indicator picker is built from the BACKEND registry; nothing here
// hard-codes an indicator's parameters or defaults. Only the picker GROUPING (Trend / Momentum /
// Volatility / Volume) is a presentation choice made here.
import type { components } from '../../api/schema'

export type IndicatorDefinition = components['schemas']['AlgorithmOut']
export type IndicatorParam = components['schemas']['ParamOut']

export type PickerGroup = 'Trend' | 'Momentum' | 'Volatility' | 'Volume'
export const PICKER_GROUPS: readonly PickerGroup[] = ['Trend', 'Momentum', 'Volatility', 'Volume']

// A display grouping for the picker, by indicator id, falling back on the backend category.
const GROUP_BY_ID: Readonly<Record<string, PickerGroup>> = {
  sma: 'Trend',
  ema: 'Trend',
  wma: 'Trend',
  rma: 'Trend',
  dmi: 'Trend',
  macd: 'Momentum',
  rsi: 'Momentum',
  stoch: 'Momentum',
  roc: 'Momentum',
  atr: 'Volatility',
  natr: 'Volatility',
  bb: 'Volatility',
  vwap: 'Volume',
  vwma: 'Volume',
  obv: 'Volume',
}

const GROUP_BY_CATEGORY: Readonly<Record<string, PickerGroup>> = {
  OVERLAY: 'Trend',
  OSCILLATOR: 'Momentum',
  MOMENTUM_MULTI_SERIES: 'Momentum',
  VOLATILITY: 'Volatility',
  TREND_STRENGTH: 'Trend',
  VOLUME_CUMULATIVE: 'Volume',
}

export function pickerGroup(definition: IndicatorDefinition): PickerGroup {
  return GROUP_BY_ID[definition.indicator_id] ?? GROUP_BY_CATEGORY[definition.category] ?? 'Trend'
}

function haystack(definition: IndicatorDefinition): string[] {
  return [
    definition.label,
    definition.indicator_id,
    ...definition.aliases,
    definition.category.replace(/_/g, ' '),
    pickerGroup(definition),
  ].map((text) => text.toLowerCase())
}

// M6.168: name, short name, aliases and category, case-insensitive. Exact and prefix matches on
// the name or id rank above substring matches; ties keep the registry order.
export function searchIndicators(
  definitions: readonly IndicatorDefinition[],
  query: string,
): IndicatorDefinition[] {
  const needle = query.trim().toLowerCase()
  if (needle === '') return [...definitions]
  const scored: { definition: IndicatorDefinition; score: number; order: number }[] = []
  definitions.forEach((definition, order) => {
    const fields = haystack(definition)
    const names = [
      definition.indicator_id.toLowerCase(),
      ...definition.aliases.map((a) => a.toLowerCase()),
    ]
    let score = 0
    if (names.includes(needle)) score = 4
    else if (names.some((n) => n.startsWith(needle))) score = 3
    else if (definition.label.toLowerCase().includes(needle)) score = 2
    else if (fields.some((f) => f.includes(needle))) score = 1
    if (score > 0) scored.push({ definition, score, order })
  })
  return scored.sort((a, b) => b.score - a.score || a.order - b.order).map((s) => s.definition)
}

export function groupForPicker(
  definitions: readonly IndicatorDefinition[],
): { group: PickerGroup; indicators: IndicatorDefinition[] }[] {
  return PICKER_GROUPS.map((group) => ({
    group,
    indicators: definitions.filter((d) => pickerGroup(d) === group),
  })).filter((entry) => entry.indicators.length > 0)
}

// M6.230: an indicator the current series cannot support is shown disabled with the reason, never
// silently hidden or substituted (e.g. no volume for VWAP/OBV/VWMA).
export interface Availability {
  enabled: boolean
  reason: string | null
}

export function indicatorAvailability(
  definition: IndicatorDefinition,
  series: { hasVolume: boolean; hasSessionAnchors: boolean },
): Availability {
  if (definition.needs_volume && !series.hasVolume) {
    return { enabled: false, reason: 'This series has no volume, which this indicator requires.' }
  }
  if (definition.needs_session_anchors && !series.hasSessionAnchors) {
    return {
      enabled: false,
      reason: 'Session boundaries for this market are not available yet.',
    }
  }
  return { enabled: true, reason: null }
}
