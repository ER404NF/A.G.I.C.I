// M5.119-M5.122: reference series (ECB rates, Treasury yields) are dated observations, not market
// bars. They get a LINE chart with no volume and no session control: converting one daily value
// to O=H=L=C would invent market structure that does not exist.
import { decimalToChartNumber } from '../../../lib/decimal'
import type { ChartSessionMode } from './chart.types'

export type ChartMode = 'MARKET_CANDLE' | 'REFERENCE_LINE'

const REFERENCE_TYPES = new Set([
  'FX_REFERENCE_PAIR',
  'TREASURY_BILL',
  'TREASURY_NOTE',
  'TREASURY_BOND',
])

export function chartModeFor(instrumentType: string): ChartMode {
  return REFERENCE_TYPES.has(instrumentType) ? 'REFERENCE_LINE' : 'MARKET_CANDLE'
}

export interface ToolbarLayout {
  seriesKind: 'candlestick' | 'line'
  showVolumePane: boolean
  showSessionControl: boolean
  showTimeframeSelector: boolean // a candlestick timeframe selector makes no sense for references
  sessionModes: readonly ChartSessionMode[]
}

export function toolbarLayoutFor(mode: ChartMode): ToolbarLayout {
  if (mode === 'REFERENCE_LINE') {
    return {
      seriesKind: 'line',
      showVolumePane: false,
      showSessionControl: false,
      showTimeframeSelector: false,
      sessionModes: ['REFERENCE_DAILY'],
    }
  }
  return {
    seriesKind: 'candlestick',
    showVolumePane: true,
    showSessionControl: true,
    showTimeframeSelector: true,
    sessionModes: ['REGULAR_ONLY', 'EXTENDED'],
  }
}

export interface ReferencePoint {
  date: string // YYYY-MM-DD, the observation date; never turned into an invented timestamp
  value: string | null // null = the source published nothing that day
}

export interface LwcLinePoint {
  time: string // business-day string, as the library accepts for date-based series
  value: number
}

// Days without a published value are simply ABSENT (a gap in the line), never drawn as zero and
// never forward-filled.
export function referenceToLinePoints(points: readonly ReferencePoint[]): LwcLinePoint[] {
  const result: LwcLinePoint[] = []
  for (const point of points) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(point.date)) {
      throw new RangeError(`not an observation date: ${JSON.stringify(point.date)}`)
    }
    if (point.value === null) continue
    result.push({ time: point.date, value: decimalToChartNumber(point.value) })
  }
  return result.sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0))
}

// M5.122: "2026-09-09 · 1.1723" over "ECB reference rate", with no live badge.
export function referenceLegend(
  point: ReferencePoint,
  sourceHeadline: string,
): { primary: string; secondary: string } {
  return {
    primary:
      point.value === null
        ? `${point.date} · no value published`
        : `${point.date} · ${point.value}`,
    secondary: sourceHeadline,
  }
}
