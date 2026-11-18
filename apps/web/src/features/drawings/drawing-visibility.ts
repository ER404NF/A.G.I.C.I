// M7.50-M7.56: which drawings are shown and which can be edited. Global toggles are transient UI
// state layered ON TOP of the persisted per-drawing flags; they never mutate a drawing.
import type { Drawing } from './drawing.types'

// M7.52: a visibility POLICY, not per-timeframe clones.
export interface DrawingVisibility {
  minTimeframeSeconds: number | null
  maxTimeframeSeconds: number | null
  explicitTimeframes: number[] | null
}

export const ALWAYS_VISIBLE: DrawingVisibility = {
  minTimeframeSeconds: null,
  maxTimeframeSeconds: null,
  explicitTimeframes: null,
}

// An explicit list, when present, is authoritative; otherwise the inclusive min/max range applies.
export function visibleOnTimeframe(policy: DrawingVisibility, timeframeSeconds: number): boolean {
  if (policy.explicitTimeframes !== null)
    return policy.explicitTimeframes.includes(timeframeSeconds)
  if (policy.minTimeframeSeconds !== null && timeframeSeconds < policy.minTimeframeSeconds) {
    return false
  }
  if (policy.maxTimeframeSeconds !== null && timeframeSeconds > policy.maxTimeframeSeconds) {
    return false
  }
  return true
}

// M7.57 / M7.58: a drawing keeps the price coordinate system it was made in (RAW or ADJUSTED:<profile>)
// and is never silently reinterpreted. The chart draws RAW bars (its bars request carries no
// adjustment parameter, CLOSEOUT 05-B19), so a drawing made on another basis is HIDDEN with a badge,
// the spec's v1 recommendation, until a conversion through the M4 corporate-action transforms exists.
// Nothing is converted and no stored anchor is touched; the drawing comes back when the bases match.
export const CHART_PRICE_BASIS = 'RAW'

export function onChartPriceBasis(
  priceBasis: string,
  chartBasis: string = CHART_PRICE_BASIS,
): boolean {
  return priceBasis === chartBasis
}

export function basisBadge(priceBasis: string, chartBasis: string = CHART_PRICE_BASIS): string {
  return `Hidden: made on ${priceBasis} prices, this chart shows ${chartBasis}`
}

export function validateVisibility(policy: DrawingVisibility): string | null {
  const { minTimeframeSeconds: min, maxTimeframeSeconds: max, explicitTimeframes: list } = policy
  for (const value of [min, max, ...(list ?? [])]) {
    if (value !== null && (!Number.isInteger(value) || value <= 0)) {
      return 'timeframes are whole seconds above zero'
    }
  }
  if (min !== null && max !== null && min > max) return 'the minimum timeframe exceeds the maximum'
  if (list !== null && list.length === 0) return 'an explicit timeframe list cannot be empty'
  return null
}

// M7.53 / M7.54 / M7.55 / M7.56: ownership.
export type DrawingScope = 'CHART' | 'LAYOUT_SYMBOL' | 'GLOBAL_SYMBOL'

export interface DrawingOwnership {
  scope: DrawingScope
  instrumentId: string
  layoutId: string | null // required for CHART and LAYOUT_SYMBOL
  chartId: string | null // required for CHART
  paneRole: string // 'PRICE' in v1; the field exists so pane drawings need no schema change
}

export interface ViewContext {
  instrumentId: string
  layoutId: string | null
  chartId: string | null
}

// A drawing on AAPL must never surface on NVDA because timestamps overlap (M7.54); the instrument
// always has to match, whatever the scope. Scope only widens WHERE the same instrument is shared.
export function ownedBy(ownership: DrawingOwnership, view: ViewContext): boolean {
  if (ownership.instrumentId !== view.instrumentId) return false
  switch (ownership.scope) {
    case 'GLOBAL_SYMBOL':
      return true
    case 'LAYOUT_SYMBOL':
      return ownership.layoutId !== null && ownership.layoutId === view.layoutId
    case 'CHART':
      return (
        ownership.layoutId !== null &&
        ownership.layoutId === view.layoutId &&
        ownership.chartId !== null &&
        ownership.chartId === view.chartId
      )
  }
}

export function validateOwnership(ownership: DrawingOwnership): string | null {
  if (ownership.instrumentId === '') return 'a drawing needs an instrument'
  if (ownership.scope !== 'GLOBAL_SYMBOL' && ownership.layoutId === null) {
    return 'this scope needs a layout'
  }
  if (ownership.scope === 'CHART' && ownership.chartId === null) return 'chart scope needs a chart'
  if (ownership.paneRole !== 'PRICE') return 'only the PRICE pane is supported in v1'
  return null
}

// Transient, non-persisted UI toggles (M7.50, M7.51).
export interface GlobalDrawingState {
  hideAll: boolean
  lockAll: boolean
}

export function isDrawn(
  drawing: Drawing,
  global: GlobalDrawingState,
  timeframeSeconds: number,
): boolean {
  if (global.hideAll || drawing.hidden) return false
  if (drawing.visibleTimeframes === null) return true
  return drawing.visibleTimeframes.includes(timeframeSeconds)
}

// Locked (per drawing or globally) drawings stay selectable but cannot be dragged or resized.
export function isMovable(drawing: Drawing, global: GlobalDrawingState): boolean {
  return !drawing.locked && !global.lockAll
}
