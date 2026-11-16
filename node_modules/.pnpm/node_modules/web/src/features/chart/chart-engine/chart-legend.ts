// M5.115-M5.118 (05-B4): what the OHLCV legend shows for one bar. Pure. Prices are the canonical
// decimal strings exactly as M4 sent them (never a float round-trip); volume is shown abbreviated
// with the exact string kept for a tooltip; a missing volume is an em dash, never 0.
import type { CanonicalChartBar } from './chart.types'
import { candleBody, formatVolume } from './chart-price-format'
import { epochNsToChartSeconds } from './chart-time'

export const NO_PRICE = '—'

// M4 sends prices padded with zeros to the storage scale ("85505.440000000000000000"). The zeros
// carry no information, so the legend drops those beyond `minDecimals`; a digit that is not zero is
// never dropped and nothing is rounded: the value is exactly the one M4 sent.
export function trimPadding(value: string, minDecimals: number): string {
  const dot = value.indexOf('.')
  if (dot === -1) return value
  const keep = dot + 1 + minDecimals
  let end = value.length
  while (end > keep && value[end - 1] === '0') end -= 1
  return end - 1 === dot ? value.slice(0, dot) : value.slice(0, end)
}

export interface LegendFields {
  timeSeconds: number | null
  open: string
  high: string
  low: string
  close: string
  volume: string
  volumeExact: string | null
  // close - open, exactly, with its sign written out (the colour is never the only signal)
  body: string
  direction: 'UP' | 'DOWN' | 'FLAT' | 'NONE'
}

export const EMPTY_FIELDS: LegendFields = {
  timeSeconds: null,
  open: NO_PRICE,
  high: NO_PRICE,
  low: NO_PRICE,
  close: NO_PRICE,
  volume: NO_PRICE,
  volumeExact: null,
  body: NO_PRICE,
  direction: 'NONE',
}

// A value the chart could not draw never reaches here as anything but text; a legend must not throw
// on a bar it was handed (an undefined point is "no value", not a crash).
function safeBody(bar: CanonicalChartBar): string | null {
  try {
    return candleBody(bar.open, bar.close)
  } catch {
    return null
  }
}

function safeVolume(volume: string | null): string {
  try {
    return formatVolume(volume)
  } catch {
    return NO_PRICE
  }
}

export function legendFields(
  bar: CanonicalChartBar | null | undefined,
  minDecimals: number = 2,
): LegendFields {
  if (bar === null || bar === undefined) return EMPTY_FIELDS
  const show = (value: string): string => trimPadding(value, minDecimals)
  const delta = safeBody(bar)
  const body = delta ?? NO_PRICE
  const direction =
    delta === null ? 'NONE' : delta.startsWith('-') ? 'DOWN' : /[1-9]/.test(delta) ? 'UP' : 'FLAT'
  return {
    timeSeconds: epochNsToChartSeconds(bar.startNs),
    open: show(bar.open),
    high: show(bar.high),
    low: show(bar.low),
    close: show(bar.close),
    volume: safeVolume(bar.volume),
    volumeExact: bar.volume,
    body: direction === 'UP' ? `+${show(body)}` : show(body),
    direction,
  }
}
