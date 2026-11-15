// M5.87-M5.91, M5.199-M5.200: the accessibility layer around a canvas chart, as pure logic. The
// canvas itself exposes nothing to assistive technology, so the region label, the textual summary,
// the keyboard model and the (throttled) announcements are built here and rendered as ordinary DOM.
import { formatPrice, type PriceFormatConfig } from './chart-price-format'
import { formatChartTime } from './chart-time'
import type { ChartTimeframe } from './chart.types'

const TIMEFRAME_WORDS: Readonly<Record<ChartTimeframe, string>> = {
  '1m': '1 minute',
  '5m': '5 minute',
  '15m': '15 minute',
  '30m': '30 minute',
  '1h': '1 hour',
  '4h': '4 hour',
  '1D': 'daily',
}

// M5.89: e.g. "AAPL candlestick chart, 15 minute".
export function chartAriaLabel(symbol: string, timeframe: ChartTimeframe): string {
  return `${symbol} candlestick chart, ${TIMEFRAME_WORDS[timeframe]}`
}

export interface ChartSummaryInput {
  symbol: string
  timeframe: ChartTimeframe
  firstChartSeconds: number | null
  lastChartSeconds: number | null
  latestClose: string | null
  priceFormat: PriceFormatConfig
  zone: string
  sourceHeadline: string
  knownGapCount: number
}

// M5.200: the textual fallback. No table of thousands of candles.
export function chartSummary(input: ChartSummaryInput): string {
  const head = `${input.symbol}, ${TIMEFRAME_WORDS[input.timeframe]} chart.`
  if (input.firstChartSeconds === null || input.lastChartSeconds === null) {
    return `${head} No data is loaded. Source: ${input.sourceHeadline}.`
  }
  const from = formatChartTime(input.firstChartSeconds, input.zone, 'dateTime')
  const to = formatChartTime(input.lastChartSeconds, input.zone, 'dateTime')
  const close =
    input.latestClose === null
      ? 'Latest close unavailable.'
      : `Latest close ${formatPrice(input.latestClose, input.priceFormat)}.`
  const gaps =
    input.knownGapCount > 0
      ? `Known data gaps: ${input.knownGapCount}.`
      : 'No known data gaps in the loaded range.'
  return `${head} Loaded from ${from} to ${to} (${input.zone}). ${close} Source: ${input.sourceHeadline}. ${gaps}`
}

export const KEYBOARD_INSTRUCTIONS =
  'Use Left and Right to move between bars, Page Up and Page Down for larger jumps, Home and End for the first and last loaded bar, plus and minus to zoom, and Enter or Space to read the current bar.'

// -- keyboard model (M5.90) ---------------------------------------------------------------------
export type KeyboardIntent =
  | { type: 'move'; delta: number }
  | { type: 'page'; direction: -1 | 1 }
  | { type: 'first' }
  | { type: 'last' }
  | { type: 'zoom'; direction: 'in' | 'out' }
  | { type: 'read' }

export interface KeyPress {
  key: string
  ctrlKey?: boolean
  altKey?: boolean
  metaKey?: boolean
}

// Never handles a key combined with Ctrl/Alt/Meta: browser and OS shortcuts stay untouched.
export function keyboardIntent(press: KeyPress): KeyboardIntent | null {
  if (press.ctrlKey || press.altKey || press.metaKey) return null
  switch (press.key) {
    case 'ArrowLeft':
      return { type: 'move', delta: -1 }
    case 'ArrowRight':
      return { type: 'move', delta: 1 }
    case 'PageUp':
      return { type: 'page', direction: -1 }
    case 'PageDown':
      return { type: 'page', direction: 1 }
    case 'Home':
      return { type: 'first' }
    case 'End':
      return { type: 'last' }
    case '+':
    case '=':
      return { type: 'zoom', direction: 'in' }
    case '-':
    case '_':
      return { type: 'zoom', direction: 'out' }
    case 'Enter':
    case ' ':
      return { type: 'read' }
    default:
      return null // Tab and everything else leave the chart region normally
  }
}

export const PAGE_JUMP_BARS = 10

// The new focused bar index after a navigation intent, clamped to the loaded bars.
export function moveFocusIndex(
  current: number,
  intent: KeyboardIntent,
  barCount: number,
  pageJump: number = PAGE_JUMP_BARS,
): number {
  if (barCount <= 0) return 0
  const clamp = (n: number): number => Math.min(barCount - 1, Math.max(0, n))
  switch (intent.type) {
    case 'move':
      return clamp(current + intent.delta)
    case 'page':
      return clamp(current + intent.direction * pageJump)
    case 'first':
      return 0
    case 'last':
      return barCount - 1
    default:
      return clamp(current)
  }
}

// -- announcements (M5.199) ---------------------------------------------------------------------
export const MIN_LIVE_ANNOUNCE_MS = 15_000

export type AnnounceKind = 'user' | 'live'

// Decides whether a message goes to the polite live region. What the user just did (moved focus,
// pressed Enter) is always spoken; streaming market updates are silent unless the user turned
// them on, and even then are spaced out.
export class LiveAnnouncer {
  private lastLiveAt: number | null = null
  liveUpdatesEnabled = false

  private readonly now: () => number

  constructor(now: () => number = Date.now) {
    this.now = now
  }

  shouldAnnounce(kind: AnnounceKind): boolean {
    if (kind === 'user') return true
    if (!this.liveUpdatesEnabled) return false
    const current = this.now()
    if (this.lastLiveAt !== null && current - this.lastLiveAt < MIN_LIVE_ANNOUNCE_MS) return false
    this.lastLiveAt = current
    return true
  }
}

// What Enter/Space and focus moves read for one bar: OHLC and volume from canonical strings.
export function describeBar(
  bar: { open: string; high: string; low: string; close: string; volume: string | null },
  chartSeconds: number,
  zone: string,
  format: PriceFormatConfig,
): string {
  const volume = bar.volume === null ? 'volume not reported' : `volume ${bar.volume}`
  return `${formatChartTime(chartSeconds, zone, 'dateTime')}: open ${formatPrice(bar.open, format)}, high ${formatPrice(bar.high, format)}, low ${formatPrice(bar.low, format)}, close ${formatPrice(bar.close, format)}, ${volume}`
}
