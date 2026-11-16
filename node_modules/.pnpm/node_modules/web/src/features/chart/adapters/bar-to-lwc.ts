// M5.11 adapters: canonical bars -> the plain shapes Lightweight Charts consumes. Structural types
// only (no import of the library, which is not installed yet); `time` is canonical UTC SECONDS
// (M5.24, M5.164) and prices are converted through the one checked decimal helper (M4.133).
import { decimalToChartNumber } from '../../../lib/decimal'
import type { MarketBar } from '../../../services/market-data.service'
import type { CanonicalChartBar } from '../chart-engine/chart.types'
import { epochNsToChartSeconds, parseEpochNs } from '../chart-engine/chart-time'

export interface LwcCandle {
  time: number
  open: number
  high: number
  low: number
  close: number
}

// A volume point, or a WHITESPACE point (time only) when the source has no volume: a missing
// volume is not drawn as a zero-height bar (M5.118).
export type LwcVolume = { time: number; value: number } | { time: number }

// M5.239 item 9: a JavaScript millisecond timestamp must not pass for nanoseconds unnoticed. Thirteen
// digits of milliseconds read as nanoseconds land in January 1970; no market data is that old, so
// anything under 10^15 ns (12 January 1970) is refused instead of drawn there. A number (rather than the
// decimal string the API sends) is refused too: it cannot hold a nanosecond timestamp exactly.
const MIN_PLAUSIBLE_EPOCH_NS = 1_000_000_000_000_000n

function nanoseconds(value: unknown, what: string): bigint {
  if (typeof value !== 'string') {
    throw new RangeError(`${what} must be a decimal string of nanoseconds, not a ${typeof value}`)
  }
  const ns = parseEpochNs(value)
  if (ns < MIN_PLAUSIBLE_EPOCH_NS) {
    throw new RangeError(`${what} ${value} is too small to be nanoseconds (milliseconds?)`)
  }
  return ns
}

// M5.239 item 15: the bar must be a possible bar: high is the top, low is the bottom (so high >= low).
function assertOhlcInvariant(bar: MarketBar): void {
  const [open, high, low, close] = [bar.open, bar.high, bar.low, bar.close].map(
    decimalToChartNumber,
  )
  const top = Math.max(open!, close!)
  const bottom = Math.min(open!, close!)
  if (high! < top || low! > bottom) {
    throw new RangeError(
      `impossible bar: open ${bar.open} high ${bar.high} low ${bar.low} close ${bar.close}`,
    )
  }
}

export function toCanonicalChartBar(
  bar: MarketBar,
  buildId: string | null = null,
): CanonicalChartBar {
  assertOhlcInvariant(bar)
  return {
    startNs: nanoseconds(bar.startNs, 'startNs'),
    endNs: nanoseconds(bar.endNs, 'endNs'),
    open: bar.open,
    high: bar.high,
    low: bar.low,
    close: bar.close,
    volume: bar.volume,
    revision: bar.revision,
    settlementState: bar.settlementState,
    buildId,
  }
}

export function barToLwcCandle(bar: CanonicalChartBar): LwcCandle {
  return {
    time: epochNsToChartSeconds(bar.startNs),
    open: decimalToChartNumber(bar.open),
    high: decimalToChartNumber(bar.high),
    low: decimalToChartNumber(bar.low),
    close: decimalToChartNumber(bar.close),
  }
}

export function barToLwcVolume(bar: CanonicalChartBar): LwcVolume {
  const time = epochNsToChartSeconds(bar.startNs)
  return bar.volume === null ? { time } : { time, value: decimalToChartNumber(bar.volume) }
}
