// M5.32-M5.35, M5.38: the timeframe model. Never parse timeframe strings ad hoc.
import type { ChartSessionMode, ChartTimeframe } from './chart.types'

export const CHART_TIMEFRAMES: readonly ChartTimeframe[] = [
  '1m',
  '5m',
  '15m',
  '30m',
  '1h',
  '4h',
  '1D',
]

export const TIMEFRAME_SECONDS: Readonly<Record<ChartTimeframe, number>> = {
  '1m': 60,
  '5m': 300,
  '15m': 900,
  '30m': 1800,
  '1h': 3600,
  '4h': 14400,
  '1D': 86400,
}

const BY_SECONDS = new Map<number, ChartTimeframe>(
  CHART_TIMEFRAMES.map((timeframe) => [TIMEFRAME_SECONDS[timeframe], timeframe]),
)

export function parseTimeframe(value: string | null | undefined): ChartTimeframe | null {
  return CHART_TIMEFRAMES.find((timeframe) => timeframe === value) ?? null
}

export function timeframeFromSeconds(seconds: number): ChartTimeframe | null {
  return BY_SECONDS.get(seconds) ?? null
}

export function isIntraday(timeframe: ChartTimeframe): boolean {
  return TIMEFRAME_SECONDS[timeframe] < TIMEFRAME_SECONDS['1D']
}

// UI defaults only (M5.38): the spec's trading-day targets converted to calendar days
// (~7/5 with weekends). Real coverage is whatever M4 has; the user can scroll further left.
export const DEFAULT_HISTORY_CALENDAR_DAYS: Readonly<Record<ChartTimeframe, number>> = {
  '1m': 7, // ~5 trading days
  '5m': 28, // ~20
  '15m': 84, // ~60
  '30m': 168, // ~120
  '1h': 365,
  '4h': 730,
  '1D': 1825, // ~5 years
}

const DAY_NS = 86_400n * 1_000_000_000n

export function defaultHistoryWindowNs(timeframe: ChartTimeframe): bigint {
  return BigInt(DEFAULT_HISTORY_CALENDAR_DAYS[timeframe]) * DAY_NS
}

export interface TimeframeAvailability {
  enabled: boolean
  // Shown as the tooltip of a disabled button so a click never fails silently (M5.35).
  reason: string | null
}

export interface SourceHistoryLimit {
  // `intraday_history_days` from `GET /market-data/sources` (yfinance: 60); null = no such limit.
  intradayHistoryDays: number | null
}

// A timeframe is enabled only if the source can provide enough history for the wanted window.
export function timeframeAvailability(
  timeframe: ChartTimeframe,
  limit: SourceHistoryLimit,
  wantedHistoryDays: number = DEFAULT_HISTORY_CALENDAR_DAYS[timeframe],
): TimeframeAvailability {
  if (
    isIntraday(timeframe) &&
    limit.intradayHistoryDays !== null &&
    wantedHistoryDays > limit.intradayHistoryDays
  ) {
    return {
      enabled: false,
      reason: `This source does not provide enough data for ${timeframe} history in the selected range.`,
    }
  }
  return { enabled: true, reason: null }
}

// M5.81: defaults per instrument kind. Backend `instrument_type` values.
export function defaultSessionMode(instrumentType: string): ChartSessionMode {
  // forex bars are labelled continuous too (ADR-0102): they exist only while quotes arrive
  if (instrumentType === 'CRYPTO_SPOT_PAIR' || instrumentType === 'FX_SPOT_PAIR')
    return 'CONTINUOUS'
  if (instrumentType === 'FX_REFERENCE_PAIR') return 'REFERENCE_DAILY' // dated observations
  if (instrumentType.startsWith('EQUITY') || instrumentType.startsWith('ETF')) return 'REGULAR_ONLY'
  return 'ALL_PROVIDER' // BIST and others: whatever the source provides, no fake extended mode
}
