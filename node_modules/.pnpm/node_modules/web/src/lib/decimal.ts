// M4.133: the ONE place a server decimal string becomes a JavaScript number, and only for
// chart rendering. Prices and volumes travel as decimal strings (exact); a chart library needs
// numbers, so the conversion is explicit and checked instead of `Number(value)` scattered around.
//
// Never use the result for money arithmetic, comparisons that must be exact, or anything that is
// sent back to the server: keep the original string for those.

const DECIMAL = /^-?\d+(\.\d+)?$/

// Doubles hold integers exactly up to 2^53 (~9.007e15); a chart value beyond 1e15 would already
// have lost fractional digits, so it is refused as implausible rather than drawn wrongly.
export const MAX_CHART_MAGNITUDE = 1e15

export function decimalToChartNumber(value: string): number {
  if (!DECIMAL.test(value)) {
    throw new RangeError(`not a decimal string: ${JSON.stringify(value)}`)
  }
  const number = Number(value)
  if (!Number.isFinite(number) || Math.abs(number) > MAX_CHART_MAGNITUDE) {
    throw new RangeError(`decimal is out of chart range: ${value}`)
  }
  return number
}

// `null` (a value the server does not have, e.g. VWAP) stays absent: it is never drawn as 0.
export function decimalToChartNumberOrNull(value: string | null): number | null {
  return value === null ? null : decimalToChartNumber(value)
}

// Nanosecond timestamps arrive as decimal strings (they exceed 2^53). Milliseconds since the
// epoch fit a double comfortably; the sub-millisecond part is dropped (display only).
const NANOSECONDS = /^\d+$/

export function nsToMilliseconds(ns: string): number {
  if (!NANOSECONDS.test(ns)) {
    throw new RangeError(`not a nanosecond timestamp: ${JSON.stringify(ns)}`)
  }
  return Number(BigInt(ns) / 1_000_000n)
}

// Exact `a - b` on decimal strings (no floating point), keeping the longer fraction length.
// Used for display-only figures such as a candle body (close - open).
function split(value: string): { negative: boolean; digits: bigint; scale: number } {
  if (!DECIMAL.test(value)) throw new RangeError(`not a decimal string: ${JSON.stringify(value)}`)
  const negative = value.startsWith('-')
  const [whole = '0', fraction = ''] = value.replace('-', '').split('.')
  const digits = BigInt(whole + fraction)
  return { negative, digits: negative ? -digits : digits, scale: fraction.length }
}

export function subtractDecimals(a: string, b: string): string {
  const left = split(a)
  const right = split(b)
  const scale = Math.max(left.scale, right.scale)
  const scaled = (x: { digits: bigint; scale: number }): bigint =>
    x.digits * 10n ** BigInt(scale - x.scale)
  const result = scaled(left) - scaled(right)
  const negative = result < 0n
  const text = (negative ? -result : result).toString().padStart(scale + 1, '0')
  const whole = text.slice(0, text.length - scale)
  const fraction = text.slice(text.length - scale)
  return `${negative ? '-' : ''}${whole}${scale > 0 ? `.${fraction}` : ''}`
}
