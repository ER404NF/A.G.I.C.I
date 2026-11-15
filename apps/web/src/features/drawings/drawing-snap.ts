// M7.43-M7.49: magnet snapping. Pure: given the pointer, the nearest bar's candidates and the mode it
// returns the anchor position to use. Candidates are supplied through a provider interface so the
// geometry code never depends on indicator internals (M7.48). Snapping only ever chooses among
// canonical values; it never invents a price.
import type { Point, PointerKind, SnapSource } from './drawing.types'

export type { SnapSource }

export type MagnetMode = 'OFF' | 'WEAK' | 'STRONG'

export interface SnapCandidate {
  source: SnapSource
  price: string // exact canonical decimal
  priceY: number // where that price sits in CSS pixels
  instanceId: string | null // the indicator instance for INDICATOR candidates
  label: string | null // e.g. "EMA" or "VWAP", carried into the anchor provenance
}

export interface SnapBar {
  timeNs: bigint
  barX: number // the bar's centre in CSS pixels
  open: string
  high: string
  low: string
  close: string
}

// M7.48: what a visible overlay indicator publishes for a bar. The engine asks; it never reaches
// into the indicator kernels.
export interface SnapCandidateProvider {
  candidatesFor(barTimeNs: bigint): readonly SnapCandidate[]
}

export interface SnapOptions {
  mode: MagnetMode
  snapToIndicators: boolean
  pointerKind: PointerKind
  // a CSS-pixel override of the weak radius; defaults are 12 (mouse/pen) and 18 (touch), M7.46
  weakRadiusPx?: number
}

export interface SnapResult {
  snapped: boolean
  timeNs: bigint | null // the snapped bar time, null when free
  price: string | null // the snapped canonical price, null when free
  y: number
  source: SnapSource
  instanceId: string | null
}

export function weakRadiusPx(kind: PointerKind, override?: number): number {
  if (override !== undefined) return override
  return kind === 'touch' ? 18 : 12
}

// M7.47: holding Ctrl/Command inverts the CURRENT magnet enablement for the moment only. The
// inverted value is derived per event and never stored. OFF becomes STRONG (a held modifier means
// "snap"), any enabled mode becomes OFF.
export function effectiveMagnet(mode: MagnetMode, modifierHeld: boolean): MagnetMode {
  if (!modifierHeld) return mode
  return mode === 'OFF' ? 'STRONG' : 'OFF'
}

export function ohlcCandidates(bar: SnapBar, priceToY: (price: string) => number): SnapCandidate[] {
  const entries: [SnapSource, string][] = [
    ['OHLC_OPEN', bar.open],
    ['OHLC_HIGH', bar.high],
    ['OHLC_LOW', bar.low],
    ['OHLC_CLOSE', bar.close],
  ]
  return entries.map(([source, price]) => ({
    source,
    price,
    priceY: priceToY(price),
    instanceId: null,
    label: null,
  }))
}

function free(pointer: Point): SnapResult {
  return {
    snapped: false,
    timeNs: null,
    price: null,
    y: pointer.y,
    source: 'FREE',
    instanceId: null,
  }
}

// `bar` is the nearest ELIGIBLE bar (the caller resolves it; null = there is none, so no snap).
// Ties resolve to the earlier candidate in the list, which keeps OHLC ahead of indicators and the
// result deterministic.
export function snap(
  pointer: Point,
  bar: SnapBar | null,
  candidates: readonly SnapCandidate[],
  options: SnapOptions,
): SnapResult {
  if (options.mode === 'OFF' || bar === null) return free(pointer)
  const eligible = candidates.filter(
    (candidate) => options.snapToIndicators || candidate.source !== 'INDICATOR',
  )
  let best: SnapCandidate | null = null
  let bestDistance = Number.POSITIVE_INFINITY
  for (const candidate of eligible) {
    const distance = Math.hypot(candidate.priceY - pointer.y, bar.barX - pointer.x)
    if (distance < bestDistance) {
      best = candidate
      bestDistance = distance
    }
  }
  if (best === null) return free(pointer)
  if (
    options.mode === 'WEAK' &&
    bestDistance > weakRadiusPx(options.pointerKind, options.weakRadiusPx)
  ) {
    return free(pointer) // outside the radius: keep the free coordinate
  }
  return {
    snapped: true,
    timeNs: bar.timeNs,
    price: best.price,
    y: best.priceY,
    source: best.source,
    instanceId: best.instanceId,
  }
}

// M7.49: provenance stored on the anchor. The canonical price is kept even if the indicator later
// recalculates; a stored drawing is never moved because an EMA changed.
export interface SnapProvenance {
  snapSource: SnapSource
  snapSourceInstanceId: string | null
}

export function provenanceOf(result: SnapResult): SnapProvenance {
  return { snapSource: result.source, snapSourceInstanceId: result.instanceId }
}
