// M5.62, M5.96-M5.97, M5.117-M5.118: price/volume formatting and scale-mode safety.
import { decimalToChartNumber, subtractDecimals } from '../../../lib/decimal'
import type { ChartPriceScaleMode } from './chart.types'

export interface InstrumentDisplayMetadata {
  instrumentType: string
  // Known price decimals / minimum move from instrument metadata, when the API provides them.
  priceDecimals?: number | null
  minMove?: string | null
}

export interface PriceFormatConfig {
  precision: number
  minMove: number
}

const MAX_PRECISION = 8

function fractionDigits(value: string): number {
  const fraction = value.split('.')[1] ?? ''
  return fraction.replace(/0+$/, '').length
}

// Never a global toFixed(2) (M5.96): equities show cents, crypto/FX can need more. The default
// per type is raised to the most fractional digits actually present in the sample values, so a
// price such as 0.000123 is not rounded away.
export function createPriceFormatter(
  metadata: InstrumentDisplayMetadata,
  sampleValues: readonly string[] = [],
): PriceFormatConfig {
  const byType =
    metadata.instrumentType === 'CRYPTO_SPOT_PAIR' || metadata.instrumentType.startsWith('FX_')
      ? 4
      : 2
  const sampled = sampleValues.reduce((most, value) => Math.max(most, fractionDigits(value)), 0)
  const precision = Math.min(
    MAX_PRECISION,
    metadata.priceDecimals != null
      ? Math.max(0, metadata.priceDecimals)
      : Math.max(byType, sampled),
  )
  const minMove =
    metadata.minMove != null && Number(metadata.minMove) > 0
      ? Number(metadata.minMove)
      : 10 ** -precision
  return { precision, minMove }
}

export function formatPrice(value: string, config: PriceFormatConfig): string {
  return decimalToChartNumber(value).toFixed(config.precision)
}

// M5.97/M5.118: K/M/B for the legend; a missing volume is an em dash, never 0. Display only:
// the canonical volume stays an exact decimal string.
export function formatVolume(value: string | null): string {
  if (value === null) return '—'
  const number = decimalToChartNumber(value)
  const abs = Math.abs(number)
  const trim = (n: number): string => n.toFixed(2).replace(/\.?0+$/, '')
  if (abs >= 1e9) return `${trim(number / 1e9)}B`
  if (abs >= 1e6) return `${trim(number / 1e6)}M`
  if (abs >= 1e3) return `${trim(number / 1e3)}K`
  return trim(number)
}

// M5.117: candle body, close - open, exactly. Not a daily percentage change.
export function candleBody(open: string, close: string): string {
  return subtractDecimals(close, open)
}

export interface ScaleAvailability {
  enabled: boolean
  reason: string | null
}

// M5.62: a log scale is meaningless with non-positive values; disable it (with a reason) rather
// than throw. Percentage/indexed depend on the first visible value, so they need one positive
// base to be meaningful.
export function scaleModeAvailability(
  mode: ChartPriceScaleMode,
  values: readonly string[],
): ScaleAvailability {
  if (mode === 'PRICE') return { enabled: true, reason: null }
  const numbers = values.map((v) => Number(v))
  if (mode === 'LOG' && numbers.some((n) => !(n > 0))) {
    return {
      enabled: false,
      reason: 'A logarithmic scale needs every price to be above zero.',
    }
  }
  if ((mode === 'PERCENT' || mode === 'INDEXED') && numbers.some((n) => n === 0)) {
    return {
      enabled: false,
      reason: 'A percentage scale needs a non-zero base price.',
    }
  }
  return { enabled: true, reason: null }
}
