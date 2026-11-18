// Exact decimal arithmetic on strings, for drawing math (Fibonacci levels, range percentages). It
// never touches floating point: every value is a BigInt scaled by a power of ten, so a level such as
// 0.618 of a 187.25 move is exact. Division is the one inexact operation and takes an explicit scale.
const DECIMAL = /^-?\d+(\.\d+)?$/

export interface Exact {
  units: bigint // the value times 10^scale
  scale: number
}

export function parseExact(text: string): Exact {
  if (!DECIMAL.test(text)) throw new RangeError(`not a decimal string: ${JSON.stringify(text)}`)
  const negative = text.startsWith('-')
  const [whole = '0', fraction = ''] = text.replace('-', '').split('.')
  const units = BigInt(whole + fraction)
  return { units: negative ? -units : units, scale: fraction.length }
}

function rescale(value: Exact, scale: number): bigint {
  return value.units * 10n ** BigInt(scale - value.scale)
}

export function addExact(a: Exact, b: Exact): Exact {
  const scale = Math.max(a.scale, b.scale)
  return { units: rescale(a, scale) + rescale(b, scale), scale }
}

export function subExact(a: Exact, b: Exact): Exact {
  const scale = Math.max(a.scale, b.scale)
  return { units: rescale(a, scale) - rescale(b, scale), scale }
}

export function mulExact(a: Exact, b: Exact): Exact {
  return { units: a.units * b.units, scale: a.scale + b.scale }
}

export function isZero(a: Exact): boolean {
  return a.units === 0n
}

// a / b rounded half away from zero to `scale` decimals. Division by zero is an error, never
// infinity.
export function divExact(a: Exact, b: Exact, scale: number): Exact {
  if (b.units === 0n) throw new RangeError('division by zero')
  const numerator = a.units * 10n ** BigInt(scale + b.scale)
  const denominator = b.units * 10n ** BigInt(a.scale)
  const negative = numerator < 0n !== denominator < 0n
  const n = numerator < 0n ? -numerator : numerator
  const d = denominator < 0n ? -denominator : denominator
  const quotient = n / d
  const rounded = (n % d) * 2n >= d ? quotient + 1n : quotient
  return { units: negative ? -rounded : rounded, scale }
}

export function compareExact(a: Exact, b: Exact): -1 | 0 | 1 {
  const scale = Math.max(a.scale, b.scale)
  const left = rescale(a, scale)
  const right = rescale(b, scale)
  return left < right ? -1 : left > right ? 1 : 0
}

// Canonical text: no trailing fractional zeros ("2.50" -> "2.5", "3.000" -> "3"), no "-0".
export function formatExact(value: Exact): string {
  const negative = value.units < 0n
  const digits = (negative ? -value.units : value.units).toString().padStart(value.scale + 1, '0')
  const whole = digits.slice(0, digits.length - value.scale)
  const fraction = digits.slice(digits.length - value.scale).replace(/0+$/, '')
  const text = fraction === '' ? whole : `${whole}.${fraction}`
  return negative && text !== '0' ? `-${text}` : text
}

// Round to at most `places` fractional digits (half away from zero), then canonical text.
export function roundExact(value: Exact, places: number): Exact {
  if (value.scale <= places) return value
  const drop = 10n ** BigInt(value.scale - places)
  const negative = value.units < 0n
  const magnitude = negative ? -value.units : value.units
  const quotient = magnitude / drop
  const rounded = (magnitude % drop) * 2n >= drop ? quotient + 1n : quotient
  return { units: negative ? -rounded : rounded, scale: places }
}
