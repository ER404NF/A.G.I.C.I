// M7.91-M7.99: the drawings layer of the chart. It is a Lightweight Charts series primitive: the library
// calls `renderer().draw` on every repaint (pan, zoom, resize, new data) and hands over a canvas
// target, and this projects the drawings for THAT view and paints them. Only TYPES are imported from
// the library, so `lwc-controller.ts` stays the one file that touches it at runtime.
//
// The primitive holds market-coordinate drawings; pixel positions are computed fresh at paint time and
// cached for the pointer (hit testing) so what you click is exactly what was painted.
import type {
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesPrimitive,
  SeriesAttachedParameter,
  SeriesType,
  Time,
} from 'lightweight-charts'
import type {
  Drawing,
  DrawingAnchor,
  DrawingTool,
  Point,
  PointerKind,
  Rect,
} from '../../drawings/drawing.types'
import { anchorFromPoint } from '../../drawings/drawing-anchor'
import { paintFrame, type PaintContext } from '../../drawings/drawing-canvas'
import { hitBounds, topmostHit, type HitCandidate } from '../../drawings/drawing-geometry'
import { renderOrder } from '../../drawings/drawing-history'
import {
  projectDrawing,
  type DrawingPalette,
  type GeometryOptions,
  type ProjectedDrawing,
  type Projector,
} from '../../drawings/drawing-projection'
import {
  effectiveMagnet,
  ohlcCandidates,
  provenanceOf,
  snap,
  type MagnetMode,
  type SnapBar,
  type SnapResult,
} from '../../drawings/drawing-snap'
import type { TextMetrics } from '../../drawings/drawing-text'
import { createTimeAxis, type TimeAxis } from '../../drawings/drawing-time-axis'
import { TOOL_CATALOG } from '../../drawings/drawing-tools'
import { decimalToChartNumber } from '../../../lib/decimal'
import { timed } from './chart-perf'

// The one bar of OHLC this primitive needs for magnet snapping (M7.43-M7.49); it never depends on
// `CanonicalChartBar` itself so this file stays decoupled from the chart engine's own bar type — the
// controller's bars satisfy this structurally, extra fields (endNs, volume) and all.
export interface OhlcBar {
  startNs: bigint
  open: string
  high: string
  low: string
  close: string
}

// A drawing plus the server-stored options that shape it (extend left/right, Fibonacci levels).
export interface DrawingItem {
  drawing: Drawing
  options: GeometryOptions
}

export type TextMeasurer = (
  text: string,
  fontSize: number,
  bold: boolean,
  italic: boolean,
) => TextMetrics

export interface DrawingsPrimitiveOptions {
  palette: DrawingPalette
  measureText: TextMeasurer
  pricePrecision?: number
  tickSize?: string | null
}

export interface DrawingHit {
  id: string
  // 'HANDLE' carries the anchor index being grabbed, 'BODY'/'LABEL' the object itself
  kind: 'BODY' | 'HANDLE' | 'LABEL'
  handle: number | null
}

export class DrawingsPrimitive implements ISeriesPrimitive<Time> {
  private attachedTo: SeriesAttachedParameter<Time, SeriesType> | null = null
  private items: DrawingItem[] = []
  private draft: DrawingItem | null = null
  private selectedId: string | null = null
  private axis: TimeAxis | null = null
  private barStarts: bigint[] = []
  private ohlcBars: Map<bigint, OhlcBar> = new Map()
  private magnetMode: MagnetMode = 'OFF'
  private pane: Rect = { left: 0, top: 0, right: 0, bottom: 0 }
  private readonly options: DrawingsPrimitiveOptions
  private hitIndex: {
    pane: Rect
    drawings: ProjectedDrawing[]
    candidates: { candidate: HitCandidate; bounds: Rect }[]
  } | null = null

  private readonly renderer: IPrimitivePaneRenderer = {
    draw: (target) => {
      target.useMediaCoordinateSpace(({ context, mediaSize }) => {
        this.pane = { left: 0, top: 0, right: mediaSize.width, bottom: mediaSize.height }
        const frame = this.frame()
        this.rememberHitFrame(frame.drawings, this.pane)
        paintFrame(context as unknown as PaintContext, {
          pane: this.pane,
          drawings: frame.drawings,
          selectedId: this.selectedId,
          draft: frame.draft,
          palette: this.options.palette,
        })
      })
    },
  }

  // one stable array: the library caches on the reference
  private readonly views: readonly IPrimitivePaneView[] = [
    { zOrder: () => 'top', renderer: () => this.renderer },
  ]

  constructor(options: DrawingsPrimitiveOptions) {
    this.options = options
  }

  // a theme change repaints the drawings in the new colours; nothing is rebuilt
  setPalette(palette: DrawingPalette): void {
    this.options.palette = palette
    this.attachedTo?.requestUpdate()
  }

  // -- library lifecycle ---------------------------------------------------------------------------
  attached(param: SeriesAttachedParameter<Time, SeriesType>): void {
    this.attachedTo = param
    this.hitIndex = null
  }

  detached(): void {
    this.attachedTo = null
    this.hitIndex = null
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this.views
  }

  updateAllViews(): void {
    // Lightweight Charts calls this before repainting a changed view. A pointer arriving before the
    // paint must project the new scale itself, never consult the previous frame's index.
    this.hitIndex = null
  }

  // -- state from the app --------------------------------------------------------------------------
  setBars(barStartsNs: readonly bigint[], stepNs: bigint): void {
    this.barStarts = [...barStartsNs]
    this.axis = createTimeAxis(this.barStarts, stepNs)
    this.hitIndex = null
    this.repaint()
  }

  // M7.43-M7.49: the OHLC a magnet can snap to, keyed by bar start (never used for painting, so no
  // repaint here — only the next pointer query sees it).
  setOhlcBars(bars: readonly OhlcBar[]): void {
    this.ohlcBars = new Map(bars.map((bar) => [bar.startNs, bar]))
  }

  setMagnetMode(mode: MagnetMode): void {
    this.magnetMode = mode
  }

  setItems(items: readonly DrawingItem[]): void {
    this.items = [...items]
    this.hitIndex = null
    this.repaint()
  }

  setDraft(draft: DrawingItem | null): void {
    this.draft = draft
    this.repaint()
  }

  setSelected(id: string | null): void {
    this.selectedId = id
    this.repaint()
  }

  private repaint(): void {
    this.attachedTo?.requestUpdate()
  }

  // -- projection ----------------------------------------------------------------------------------
  private projector(pane: Rect): Projector | null {
    const attached = this.attachedTo
    if (attached === null) return null
    const timeScale = attached.chart.timeScale()
    const series = attached.series
    return {
      x: (timeNs) => {
        if (this.axis === null) return Number.NaN
        return timeScale.logicalToCoordinate(this.axis.logicalOf(timeNs) as never) ?? Number.NaN
      },
      y: (price) => {
        try {
          return series.priceToCoordinate(decimalToChartNumber(price))
        } catch {
          return null
        }
      },
      pane,
      measureText: this.options.measureText,
      formatPrice: (price) => price,
      pricePrecision: this.options.pricePrecision ?? 2,
      barStartsNs: this.barStarts,
      tickSize: this.options.tickSize ?? null,
      palette: this.options.palette,
    }
  }

  // The pane 0 rectangle in chart pixels. Painting learns it from the canvas; the pointer (which can
  // act before the first paint after a resize) asks the chart directly.
  private currentPane(): Rect {
    const attached = this.attachedTo
    if (attached === null) return this.pane
    try {
      const size = attached.chart.paneSize(0)
      return { left: 0, top: 0, right: size.width, bottom: size.height }
    } catch {
      return this.pane
    }
  }

  private frame(pane: Rect = this.pane): {
    drawings: ProjectedDrawing[]
    draft: ProjectedDrawing | null
  } {
    return timed('drawing-frame', () => {
      const projector = this.projector(pane)
      if (projector === null) return { drawings: [], draft: null }
      const optionsById = new Map(this.items.map((item) => [item.drawing.id, item.options]))
      const ordered = renderOrder(this.items.map((item) => item.drawing))
      const drawings: ProjectedDrawing[] = []
      for (const drawing of ordered) {
        if (drawing.hidden) continue
        const projected = projectDrawing(drawing, optionsById.get(drawing.id)!, projector)
        if (projected !== null) drawings.push(projected)
      }
      const draft =
        this.draft === null
          ? null
          : projectDrawing(this.draft.drawing, this.draft.options, projector)
      return { drawings, draft }
    })
  }

  private rememberHitFrame(drawings: ProjectedDrawing[], pane: Rect): void {
    const zOrder = new Map(this.items.map((item) => [item.drawing.id, item.drawing.zIndex]))
    const candidates = drawings.flatMap((drawing) =>
      drawing.hit.flatMap((geometry) => {
        const bounds = hitBounds(geometry, pane)
        return bounds === null
          ? []
          : [
              {
                candidate: {
                  id: drawing.id,
                  zIndex: zOrder.get(drawing.id) ?? 0,
                  hidden: false,
                  selected: false,
                  geometry,
                },
                bounds,
              },
            ]
      }),
    )
    this.hitIndex = { pane: { ...pane }, drawings, candidates }
  }

  private indexedFrame(pane: Rect): NonNullable<DrawingsPrimitive['hitIndex']> {
    const cached = this.hitIndex
    if (
      cached !== null &&
      cached.pane.left === pane.left &&
      cached.pane.top === pane.top &&
      cached.pane.right === pane.right &&
      cached.pane.bottom === pane.bottom
    ) {
      return cached
    }
    const { drawings } = this.frame(pane)
    this.rememberHitFrame(drawings, pane)
    return this.hitIndex!
  }

  // -- pointer -------------------------------------------------------------------------------------
  // What is under `point` (chart pixels), using the CURRENT view. Handles of the selected drawing
  // win over any body, then the topmost body wins (M7.10, M7.78).
  drawingAt(point: Point, pointer: PointerKind = 'mouse'): DrawingHit | null {
    return timed('drawing-hit', () => {
      const { drawings, candidates } = this.indexedFrame(this.currentPane())
      if (this.selectedId !== null) {
        const selected = drawings.find((drawing) => drawing.id === this.selectedId)
        if (selected !== undefined) {
          const radius = pointer === 'touch' ? 14 : pointer === 'pen' ? 10 : 8
          let best: { index: number; distance: number } | null = null
          selected.handles.forEach((handle, index) => {
            const distance = Math.hypot(point.x - handle.x, point.y - handle.y)
            if (distance <= radius && (best === null || distance < best.distance)) {
              best = { index, distance }
            }
          })
          if (best !== null) {
            return { id: selected.id, kind: 'HANDLE', handle: (best as { index: number }).index }
          }
        }
      }
      const nearby = candidates.flatMap(({ candidate, bounds }) =>
        point.x >= bounds.left &&
        point.x <= bounds.right &&
        point.y >= bounds.top &&
        point.y <= bounds.bottom
          ? [candidate]
          : [],
      )
      const found = topmostHit(nearby, point, pointer)
      if (found === null) return null
      return {
        id: found.id,
        kind: found.hit.kind === 'LABEL' ? 'LABEL' : 'BODY',
        handle: null,
      }
    })
  }

  // The market anchor for a pointer position, or null while the chart cannot answer yet. When a
  // magnet is enabled the PRICE is pulled onto the nearest bar's OHLC (M7.43-M7.49); the time is left
  // alone, since `anchorFromPoint` already rounds it to that same nearest bar. `modifierHeld`
  // (Ctrl/Cmd, M7.47) inverts the magnet for THIS call only — `this.magnetMode` itself is never
  // touched, so a later call without the modifier sees the persistent setting exactly as before.
  anchorAt(
    point: Point,
    tool: DrawingTool,
    pointerKind: PointerKind = 'mouse',
    modifierHeld = false,
  ): DrawingAnchor | null {
    const attached = this.attachedTo
    if (attached === null) return null
    const timeScale = attached.chart.timeScale()
    const raw = anchorFromPoint(
      {
        axis: this.axis,
        logicalAt: (x) => timeScale.coordinateToLogical(x),
        priceAt: (y) => attached.series.coordinateToPrice(y),
      },
      point,
      tool,
    )
    const mode = effectiveMagnet(this.magnetMode, modifierHeld)
    if (raw === null || raw.price === null || mode === 'OFF') return raw
    if (TOOL_CATALOG[tool].axes === 'TIME_ONLY') return raw
    const result = this.snapDecision(point, pointerKind, mode)
    if (result === null || !result.snapped || result.price === null) return raw
    // M7.49: the provenance travels WITH the price it produced, from the same decision — never
    // recomputed separately, so the two can never disagree about where this price came from.
    return { ...raw, price: result.price, ...provenanceOf(result) }
  }

  // The nearest bar under `point.x` (same rounding `anchorFromPoint` uses for its time, so the two
  // never disagree on which bar is "under" the pointer), its OHLC as snap candidates, and the result
  // of the pure `snap()` decision — or null when there is nothing to snap to (no bar, bar has no
  // recorded OHLC, or the chart cannot answer this frame). `mode` is whatever `anchorAt` already
  // resolved (the persistent setting, or its Ctrl/Cmd-inverted counterpart for this one call).
  private snapDecision(
    point: Point,
    pointerKind: PointerKind,
    mode: MagnetMode,
  ): SnapResult | null {
    const attached = this.attachedTo
    if (attached === null || this.axis === null) return null
    const logical = attached.chart.timeScale().coordinateToLogical(point.x)
    if (logical === null) return null
    const barStart = this.barStarts[Math.round(logical)]
    if (barStart === undefined) return null
    const bar = this.ohlcBars.get(barStart)
    if (bar === undefined) return null
    const projector = this.projector(this.currentPane())
    if (projector === null) return null
    const barX = projector.x(barStart)
    if (!Number.isFinite(barX)) return null
    const snapBar: SnapBar = { timeNs: barStart, barX, ...bar }
    const candidates = ohlcCandidates(snapBar, (price) => projector.y(price) ?? Number.NaN).filter(
      (candidate) => Number.isFinite(candidate.priceY),
    )
    return snap(point, snapBar, candidates, {
      mode,
      snapToIndicators: false,
      pointerKind,
    })
  }

  // The inverse of `anchorAt`: where a stored anchor currently sits on screen, so a whole-drawing
  // drag can measure a pixel delta and re-derive every anchor's new position with `anchorAt` (M7.9).
  // Null while the chart cannot answer, or for the one axis a tool's anchor never has (a horizontal
  // line's anchor has no time): the caller only ever reads the axis it asked `anchorAt` to fill in.
  projectAnchor(anchor: DrawingAnchor): Point | null {
    const projector = this.projector(this.currentPane())
    if (projector === null) return null
    if (anchor.timeNs === null && anchor.price === null) return null
    const x = anchor.timeNs === null ? 0 : projector.x(anchor.timeNs)
    const y = anchor.price === null ? 0 : projector.y(anchor.price)
    if (y === null || !Number.isFinite(x)) return null
    return { x, y }
  }

  paneRect(): Rect {
    return this.currentPane()
  }
}
