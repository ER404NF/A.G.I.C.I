// M7.26-M7.28: range tool calculations. Signs are preserved (a fall is negative, never shown as a
// magnitude unless a display option asks), prices stay exact, percentages guard a zero base, and a
// volume total is only reported when the interval's M4 coverage is complete.
import {
  addExact,
  divExact,
  formatExact,
  isZero,
  mulExact,
  parseExact,
  roundExact,
  subExact,
} from '../../lib/exact-decimal'

export interface PriceRangeResult {
  delta: string // P2 - P1, signed
  percent: string | null // (P2 / P1 - 1) * 100, null when P1 is zero
  ticks: string | null // delta / tick size, null when the tick size is unknown or zero
}

export function priceRange(
  p1: string,
  p2: string,
  tickSize: string | null = null,
): PriceRangeResult {
  const first = parseExact(p1)
  const second = parseExact(p2)
  const delta = subExact(second, first)
  const percent = isZero(first)
    ? null
    : formatExact(roundExact(mulExact(divExact(delta, first, 14), parseExact('100')), 6))
  let ticks: string | null = null
  if (tickSize !== null) {
    const tick = parseExact(tickSize)
    if (!isZero(tick)) ticks = formatExact(roundExact(divExact(delta, tick, 8), 4))
  }
  return { delta: formatExact(delta), percent, ticks }
}

const NS_PER_SECOND = 1_000_000_000n

// Elapsed WALL-CLOCK time between two anchors (not a bar count), signed. Rendered as d h m s.
export function elapsed(startNs: bigint, endNs: bigint): { negative: boolean; text: string } {
  const negative = endNs < startNs
  let seconds = (negative ? startNs - endNs : endNs - startNs) / NS_PER_SECOND
  const days = seconds / 86_400n
  seconds -= days * 86_400n
  const hours = seconds / 3_600n
  seconds -= hours * 3_600n
  const minutes = seconds / 60n
  seconds -= minutes * 60n
  const parts: string[] = []
  if (days > 0n) parts.push(`${days}d`)
  if (hours > 0n) parts.push(`${hours}h`)
  if (minutes > 0n) parts.push(`${minutes}m`)
  if (seconds > 0n || parts.length === 0) parts.push(`${seconds}s`)
  return { negative, text: `${negative ? '-' : ''}${parts.join(' ')}` }
}

// The number of bar steps between two times on the ACTUAL bar sequence (M7.26): closures make this
// differ from elapsed time. `barStarts` must be sorted ascending.
export function barCountBetween(
  startNs: bigint,
  endNs: bigint,
  barStarts: readonly bigint[],
): number {
  const lowerBound = (target: bigint): number => {
    let low = 0
    let high = barStarts.length
    while (low < high) {
      const middle = (low + high) >> 1
      if (barStarts[middle]! < target) low = middle + 1
      else high = middle
    }
    return low
  }
  const [from, to] = startNs <= endNs ? [startNs, endNs] : [endNs, startNs]
  const count = lowerBound(to) - lowerBound(from)
  return startNs <= endNs ? count : -count
}

export type VolumeResult =
  { status: 'COMPLETE'; total: string } | { status: 'UNAVAILABLE'; reason: string }

export interface VolumeBar {
  startNs: bigint
  volume: string | null // null = the source did not report it
}

// M7.28: never sum partial volume as if it were complete. Volume is only reported when M4 says the
// whole interval is covered with no known gap AND every bar in it reported a volume.
export function rangeVolume(
  bars: readonly VolumeBar[],
  startNs: bigint,
  endNs: bigint,
  coverageComplete: boolean,
): VolumeResult {
  if (!coverageComplete)
    return { status: 'UNAVAILABLE', reason: 'Volume: unavailable / incomplete' }
  const [from, to] = startNs <= endNs ? [startNs, endNs] : [endNs, startNs]
  let total = parseExact('0')
  for (const bar of bars) {
    if (bar.startNs < from || bar.startNs > to) continue
    if (bar.volume === null) {
      return { status: 'UNAVAILABLE', reason: 'Volume: unavailable / incomplete' }
    }
    total = addExact(total, parseExact(bar.volume))
  }
  return { status: 'COMPLETE', total: formatExact(total) }
}
