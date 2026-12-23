// M7.29-M7.42, M7.71: Fibonacci levels. Level prices are computed with EXACT decimal arithmetic on
// the stored anchor prices (linear mode), never with floats. The log-scale variant necessarily uses
// floating point (ln/exp) and is labelled as such. Nothing here draws: it produces the numbers a
// renderer and a hit-test index consume.
import {
  addExact,
  compareExact,
  formatExact,
  mulExact,
  parseExact,
  roundExact,
  subExact,
} from '../../lib/exact-decimal'

export interface FibLevel {
  ratio: string // an exact decimal string; duplicates are legal so this is a list, not a map key
  visible: boolean
  colorToken: string
  lineWidth: number
  lineStyle: 'solid' | 'dashed' | 'dotted'
  label: string | null
}

// M7.31: PROJECT defaults. Not claimed to be TradingView's own preset until verified against its UI.
export const DEFAULT_RETRACEMENT_RATIOS = ['0', '0.236', '0.382', '0.5', '0.618', '0.786', '1']
// M7.41: the project extension preset, likewise not a TradingView claim.
export const DEFAULT_EXTENSION_RATIOS = ['0', '0.618', '1', '1.272', '1.618', '2', '2.618']
export const MAX_LEVELS = 24 // the TradingView-compat profile limit
const FIB_RATIO_BOUND = parseExact('1000')
// The server's per-level limits (drawings/validation.py); a contract test holds them equal.
export const MAX_LEVEL_LABEL_CHARS = 40
export const MAX_COLOR_TOKEN_CHARS = 40
const COLOR_TOKEN = new RegExp(`^[A-Za-z0-9_.#:-]{1,${MAX_COLOR_TOKEN_CHARS}}$`)

export function defaultLevels(ratios: readonly string[]): FibLevel[] {
  return ratios.map((ratio) => ({
    ratio,
    visible: true,
    colorToken: 'fib-default',
    lineWidth: 1,
    lineStyle: 'solid',
    label: null,
  }))
}

// Negative levels and levels above 1 are allowed (M7.31). Duplicates are allowed too.
export function validateLevels(levels: readonly FibLevel[]): string | null {
  if (levels.length === 0) return 'at least one level is needed'
  if (levels.length > MAX_LEVELS) return `at most ${MAX_LEVELS} levels are supported`
  for (const level of levels) {
    let ratio
    try {
      ratio = parseExact(level.ratio)
    } catch {
      return `level ${JSON.stringify(level.ratio)} is not a decimal number`
    }
    const magnitude = ratio.units < 0n ? { ...ratio, units: -ratio.units } : ratio
    if (compareExact(magnitude, FIB_RATIO_BOUND) === 1) {
      return 'a level ratio must be within -1000 to 1000'
    }
    if (!Number.isInteger(level.lineWidth) || level.lineWidth < 1 || level.lineWidth > 10) {
      return 'a level line width must be a whole number from 1 to 10'
    }
    if (!COLOR_TOKEN.test(level.colorToken))
      return 'a level color must be a short token or hex value'
    if (level.label !== null && level.label.length > MAX_LEVEL_LABEL_CHARS) {
      return `a level label is limited to ${MAX_LEVEL_LABEL_CHARS} characters`
    }
  }
  return null
}

export type FibCalculationMode = 'AUTO' | 'LINEAR' | 'LOG'
export type EffectiveFibMode = 'LINEAR' | 'LOG'

// M7.39: chart scale and Fib calculation mode are separate properties. AUTO follows the chart's
// scale at the moment it is resolved; the EFFECTIVE mode is what gets persisted in snapshots.
export function resolveFibMode(mode: FibCalculationMode, chartIsLog: boolean): EffectiveFibMode {
  if (mode === 'AUTO') return chartIsLog ? 'LOG' : 'LINEAR'
  return mode
}

export interface Endpoints {
  p0: string
  p1: string
}

// M7.35: `reverse` swaps the EFFECTIVE endpoints for the calculation; stored anchors never change.
export function effectiveEndpoints(anchors: Endpoints, reverse: boolean): Endpoints {
  return reverse ? { p0: anchors.p1, p1: anchors.p0 } : anchors
}

// M7.30: P(r) = P0 + r (P1 - P0), exact. r = 0 gives P0 and r = 1 gives P1.
export function retracementPrice(p0: string, p1: string, ratio: string): string {
  const start = parseExact(p0)
  const move = subExact(parseExact(p1), start)
  return formatExact(addExact(start, mulExact(parseExact(ratio), move)))
}

// M7.38: ln P(r) = ln P0 + r (ln P1 - ln P0), for positive prices only. Floating point, so the
// result is rounded to 12 significant decimals and is NOT exact.
export function logRetracementPrice(p0: string, p1: string, ratio: string): string {
  const a = Number(p0)
  const b = Number(p1)
  if (!(a > 0) || !(b > 0)) throw new RangeError('log Fibonacci needs both prices above zero')
  const r = Number(ratio)
  if (!Number.isFinite(r)) throw new RangeError('the ratio is not a number')
  const value = Math.exp(Math.log(a) + r * (Math.log(b) - Math.log(a)))
  return formatExact(roundExact(parseExact(value.toFixed(12)), 12))
}

// M7.40: P(r) = P2 + r (P1 - P0). r = 1 gives the retracement end plus the original move.
export function extensionPrice(p0: string, p1: string, p2: string, ratio: string): string {
  const move = subExact(parseExact(p1), parseExact(p0))
  return formatExact(addExact(parseExact(p2), mulExact(parseExact(ratio), move)))
}

// M7.34: how a retracement level relates to the move.
export type LevelZone = 'INTERNAL' | 'AT_ANCHOR' | 'EXTERNAL' | 'EXTENSION'

export function levelZone(ratio: string): LevelZone {
  const r = parseExact(ratio)
  if (r.units === 0n) return 'AT_ANCHOR' // r = 0: P0
  const one = 10n ** BigInt(r.scale)
  if (r.units === one) return 'AT_ANCHOR' // r = 1: P1
  if (r.units < 0n) return 'EXTENSION' // r < 0
  return r.units < one ? 'INTERNAL' : 'EXTERNAL' // 0 < r < 1, r > 1
}

export interface ComputedLevel {
  index: number // position in the level list, the identity a hit test returns (FIB_LEVEL_n)
  ratio: string
  price: string
  visible: boolean
  zone: LevelZone
}

export interface RetracementInput {
  p0: string
  p1: string
  reverse: boolean
  mode: EffectiveFibMode
  levels: readonly FibLevel[]
}

export function computeRetracement(input: RetracementInput): ComputedLevel[] {
  const { p0, p1 } = effectiveEndpoints({ p0: input.p0, p1: input.p1 }, input.reverse)
  return input.levels.map((level, index) => ({
    index,
    ratio: level.ratio,
    price:
      input.mode === 'LOG'
        ? logRetracementPrice(p0, p1, level.ratio)
        : retracementPrice(p0, p1, level.ratio),
    visible: level.visible,
    zone: levelZone(level.ratio),
  }))
}

// M7.42: the exact TradingView 3-point log extension formula is not public, so only the linear mode
// exists and it is the PLATFORM_V1 formula.
export function computeExtension(
  p0: string,
  p1: string,
  p2: string,
  levels: readonly FibLevel[],
): ComputedLevel[] {
  return levels.map((level, index) => ({
    index,
    ratio: level.ratio,
    price: extensionPrice(p0, p1, p2, level.ratio),
    visible: level.visible,
    zone: levelZone(level.ratio),
  }))
}

// M7.33 / M7.71: the text a level label shows. The price is rounded to the instrument's display
// precision for DISPLAY only; the exact value stays in the computed level.
export interface LabelOptions {
  showRatio: boolean
  showPercent: boolean
  showPrice: boolean
  pricePrecision: number
}

export function levelLabel(
  level: FibLevel,
  computed: ComputedLevel,
  options: LabelOptions,
): string {
  if (level.label !== null && level.label !== '') return level.label
  const parts: string[] = []
  if (options.showRatio) parts.push(formatExact(parseExact(computed.ratio)))
  if (options.showPercent) {
    const percent = mulExact(parseExact(computed.ratio), parseExact('100'))
    parts.push(`${formatExact(roundExact(percent, 2))}%`)
  }
  if (options.showPrice) {
    const price = roundExact(parseExact(computed.price), options.pricePrecision)
    const fixed = formatExact(price)
    const [whole = '0', fraction = ''] = fixed.split('.')
    parts.push(
      options.pricePrecision > 0
        ? `${whole}.${fraction.padEnd(options.pricePrecision, '0')}`
        : whole,
    )
  }
  return parts.join(' ')
}
