// M7.3, M7.6: a pointer position becomes a MARKET anchor (canonical time + exact decimal price), the
// only thing ever stored. Pixels are turned back into a time by the same bar axis the projector uses,
// snapped to the nearest bar so a placed point sits on a candle rather than in the gap beside it, and
// into a price by the chart's price scale. Which of the two an anchor keeps depends on the tool: a
// horizontal line has only a price, a vertical line only a time (M7.2).
import type { DrawingAnchor, DrawingTool, Point } from './drawing.types'
import type { TimeAxis } from './drawing-time-axis'
import { TOOL_CATALOG } from './drawing-tools'

// A price from the scale is a double; the stored value is a decimal STRING. 8 decimals covers every
// tick size this platform handles (crypto included); trailing zeros are dropped and "-0" never appears.
export const MAX_ANCHOR_DECIMALS = 8

export function priceToDecimalString(price: number): string | null {
  if (!Number.isFinite(price) || Math.abs(price) >= 1e15) return null
  const text = price.toFixed(MAX_ANCHOR_DECIMALS)
  const trimmed = text.includes('.') ? text.replace(/0+$/, '').replace(/\.$/, '') : text
  return trimmed === '-0' || trimmed === '' ? '0' : trimmed
}

export interface AnchorSource {
  axis: TimeAxis | null
  logicalAt(x: number): number | null // the chart's time scale, pixel -> fractional bar index
  priceAt(y: number): number | null // the chart's price scale, pixel -> price
}

export function anchorFromPoint(
  source: AnchorSource,
  point: Point,
  tool: DrawingTool,
  paneRole = 'PRICE',
): DrawingAnchor | null {
  const needs = TOOL_CATALOG[tool].axes
  let timeNs: bigint | null = null
  let price: string | null = null
  if (needs !== 'PRICE_ONLY') {
    const logical = source.logicalAt(point.x)
    if (logical === null || source.axis === null) return null
    timeNs = source.axis.timeOf(Math.round(logical))
  }
  if (needs !== 'TIME_ONLY') {
    const raw = source.priceAt(point.y)
    if (raw === null) return null
    price = priceToDecimalString(raw)
    if (price === null) return null
  }
  return { timeNs, logicalBarKey: null, price, paneRole }
}
