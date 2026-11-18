// M7.10-M7.28, M7.29-M7.42: turn a drawing (market coordinates) into what a renderer paints and what
// a pointer can hit (pixel coordinates), for the CURRENT view. Pure: the chart supplies a `Projector`
// (how a time and a price become pixels, the pane rectangle, how wide text is), and this returns
// shapes, hit geometry and handle positions. Nothing here touches the chart library or the DOM, so
// every tool is testable with plain numbers, and the same output drives drawing and hit testing.
import { isHexColor, withAlpha } from '../../lib/color'
import type { Drawing, DrawingAnchor, DrawingStyle, Point, Rect } from './drawing.types'
import {
  arrowheadWings,
  clipHorizontal,
  clipHorizontalRay,
  clipLine,
  clipRay,
  clipSegment,
  clipVertical,
  type Geometry,
} from './drawing-geometry'
import {
  computeExtension,
  computeRetracement,
  DEFAULT_EXTENSION_RATIOS,
  DEFAULT_RETRACEMENT_RATIOS,
  defaultLevels,
  levelLabel,
  resolveFibMode,
  type ComputedLevel,
  type FibCalculationMode,
  type FibLevel,
} from './drawing-fib'
import { barCountBetween, elapsed, priceRange } from './drawing-range'
import { textRect, type TextAlign, type TextMetrics } from './drawing-text'

// -- what a renderer paints --------------------------------------------------------------------------
export interface StrokeStyle {
  color: string
  width: number
  dash: number[]
}

export interface LineShape {
  kind: 'line'
  a: Point
  b: Point
  stroke: StrokeStyle
}

export interface RectShape {
  kind: 'rect'
  rect: Rect
  fill: string | null
  stroke: StrokeStyle | null
}

export interface TextShape {
  kind: 'text'
  at: Point // the anchor: the text is vertically centred on it
  text: string
  align: TextAlign
  color: string
  fontSize: number
  bold: boolean
  italic: boolean
  background: string | null
}

export interface ArrowheadShape {
  kind: 'arrowhead'
  tip: Point
  wings: [Point, Point]
  color: string
  width: number
}

export type Shape = LineShape | RectShape | TextShape | ArrowheadShape

export interface ProjectedDrawing {
  id: string
  shapes: Shape[]
  hit: Geometry[] // several for compound tools (each Fibonacci level, an infinite line's two rays)
  handles: Point[] // where the anchors are on screen, shown and grabbed while selected
}

// -- what the chart provides -------------------------------------------------------------------------
export interface DrawingPalette {
  line: string
  text: string
  textBackground: string
  up: string
  down: string
  fib: string
  // named colour tokens a drawing's style may use instead of a raw hex value
  tokens: Readonly<Record<string, string>>
}

export interface Projector {
  x(timeNs: bigint): number
  y(price: string): number | null // null while the price scale is not laid out yet
  pane: Rect
  measureText(text: string, fontSize: number, bold: boolean, italic: boolean): TextMetrics
  formatPrice(price: string): string
  pricePrecision: number
  barStartsNs: readonly bigint[]
  tickSize: string | null
  palette: DrawingPalette
}

// The server-stored `geometry_options`, read defensively: a wrongly-typed value is ignored.
export interface GeometryOptions {
  extendLeft: boolean
  extendRight: boolean
  reverse: boolean
  mode: FibCalculationMode
  levels: FibLevel[] | null
}

export const NO_OPTIONS: GeometryOptions = {
  extendLeft: false,
  extendRight: false,
  reverse: false,
  mode: 'AUTO',
  levels: null,
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function levelFromRaw(raw: unknown): FibLevel | null {
  if (!isRecord(raw) || typeof raw.ratio !== 'string') return null
  const style = raw.line_style
  return {
    ratio: raw.ratio,
    visible: raw.visible !== false,
    colorToken: typeof raw.color_token === 'string' ? raw.color_token : 'fib-default',
    lineWidth: typeof raw.line_width === 'number' ? raw.line_width : 1,
    lineStyle: style === 'dashed' || style === 'dotted' ? style : 'solid',
    label: typeof raw.label === 'string' ? raw.label : null,
  }
}

export function geometryOptionsFrom(raw: Record<string, unknown>): GeometryOptions {
  const mode = raw.calculation_mode
  const levels = Array.isArray(raw.levels)
    ? raw.levels.map(levelFromRaw).filter((level): level is FibLevel => level !== null)
    : null
  return {
    extendLeft: raw.extend_left === true,
    extendRight: raw.extend_right === true,
    reverse: raw.reverse === true,
    mode: mode === 'LINEAR' || mode === 'LOG' ? mode : 'AUTO',
    levels: levels !== null && levels.length > 0 ? levels : null,
  }
}

// -- style -------------------------------------------------------------------------------------------
// A colour reaches the canvas only if it is a hex value or one of the palette's named tokens; anything
// else falls back, because a canvas keeps its PREVIOUS colour when given one it cannot parse.
export function resolveColor(value: unknown, palette: DrawingPalette, fallback: string): string {
  if (typeof value !== 'string') return fallback
  const trimmed = value.trim()
  if (isHexColor(trimmed)) return trimmed
  return palette.tokens[trimmed] ?? fallback
}

function clampNumber(value: unknown, low: number, high: number, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value)
    ? Math.min(high, Math.max(low, value))
    : fallback
}

function dashOf(kind: unknown): number[] {
  if (kind === 'dashed') return [6, 4]
  if (kind === 'dotted') return [2, 3]
  return []
}

function strokeOf(
  style: DrawingStyle,
  palette: DrawingPalette,
  fallbackColor?: string,
): StrokeStyle {
  return {
    color: resolveColor(style.color, palette, fallbackColor ?? palette.line),
    width: Math.round(clampNumber(style.line_width, 1, 10, 2)),
    dash: dashOf(style.line_style),
  }
}

function fillOf(
  style: DrawingStyle,
  palette: DrawingPalette,
  base: string,
  opacity = 0.12,
): string {
  const color = resolveColor(style.fill_color, palette, base)
  return withAlpha(color, clampNumber(style.fill_opacity, 0, 1, opacity))
}

// -- helpers -----------------------------------------------------------------------------------------
function pointOf(projector: Projector, anchor: DrawingAnchor): Point | null {
  if (anchor.timeNs === null || anchor.price === null) return null
  const y = projector.y(anchor.price)
  const x = projector.x(anchor.timeNs)
  // the time scale is not laid out yet (or the position is not a number): skip, never guess
  return y === null || !Number.isFinite(x) || !Number.isFinite(y) ? null : { x, y }
}

function line(a: Point, b: Point, stroke: StrokeStyle): LineShape {
  return { kind: 'line', a, b, stroke }
}

function clippedLine(clipped: [Point, Point] | null, stroke: StrokeStyle): LineShape[] {
  return clipped === null ? [] : [line(clipped[0], clipped[1], stroke)]
}

function signed(text: string): string {
  return text.startsWith('-') || /^0(\.0+)?$/.test(text) ? text : `+${text}`
}

function labelShape(
  projector: Projector,
  style: DrawingStyle,
  text: string,
  at: Point,
  align: TextAlign = 'center',
): TextShape {
  const { palette } = projector
  return {
    kind: 'text',
    at,
    text,
    align,
    color: resolveColor(style.text_color, palette, palette.text),
    fontSize: Math.round(clampNumber(style.font_size, 8, 72, 12)),
    bold: style.bold === true,
    italic: style.italic === true,
    background: resolveColor(style.background_color, palette, palette.textBackground),
  }
}

// Text a line-like drawing carries (M7.67): drawn just above the middle of the visible line.
function captionOf(drawing: Drawing, projector: Projector, a: Point, b: Point): TextShape[] {
  if (drawing.text === null || drawing.text === '') return []
  const middle = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 - 10 }
  return [labelShape(projector, drawing.style, drawing.text, middle)]
}

function rectOf(a: Point, b: Point): Rect {
  return {
    left: Math.min(a.x, b.x),
    top: Math.min(a.y, b.y),
    right: Math.max(a.x, b.x),
    bottom: Math.max(a.y, b.y),
  }
}

// -- the tools ---------------------------------------------------------------------------------------
type Points = Point[]

function requirePoints(drawing: Drawing, projector: Projector, count: number): Points | null {
  if (drawing.anchors.length < count) return null
  const points: Points = []
  for (const anchor of drawing.anchors.slice(0, count)) {
    const point = pointOf(projector, anchor)
    if (point === null) return null
    points.push(point)
  }
  return points
}

function trendLike(
  drawing: Drawing,
  options: GeometryOptions,
  projector: Projector,
  forceRight: boolean,
): ProjectedDrawing | null {
  const points = requirePoints(drawing, projector, 2)
  if (points === null) return null
  const [a, b] = points as [Point, Point]
  const { pane } = projector
  const right = forceRight || options.extendRight
  const left = options.extendLeft
  let clipped: [Point, Point] | null
  let hit: Geometry[]
  if (left && right) {
    clipped = clipLine(a, b, pane)
    hit = [
      { kind: 'RAY', a, b },
      { kind: 'RAY', a: b, b: a },
    ]
  } else if (right) {
    clipped = clipRay(a, b, pane)
    hit = [{ kind: 'RAY', a, b }]
  } else if (left) {
    clipped = clipRay(b, a, pane)
    hit = [{ kind: 'RAY', a: b, b: a }]
  } else {
    clipped = clipSegment(a, b, pane)
    hit = [{ kind: 'SEGMENT', a, b }]
  }
  const stroke = strokeOf(drawing.style, projector.palette)
  return {
    id: drawing.id,
    shapes: [...clippedLine(clipped, stroke), ...captionOf(drawing, projector, a, b)],
    hit,
    handles: [a, b],
  }
}

function horizontalLine(drawing: Drawing, projector: Projector): ProjectedDrawing | null {
  const anchor = drawing.anchors[0]
  if (anchor === undefined || anchor.price === null) return null
  const y = projector.y(anchor.price)
  if (y === null) return null
  const stroke = strokeOf(drawing.style, projector.palette)
  const { pane } = projector
  const shapes: Shape[] = clippedLine(clipHorizontal(y, pane), stroke)
  if (shapes.length > 0 && drawing.text !== null && drawing.text !== '') {
    shapes.push(
      labelShape(projector, drawing.style, drawing.text, { x: pane.left + 8, y: y - 10 }, 'left'),
    )
  }
  return { id: drawing.id, shapes, hit: [{ kind: 'HLINE', y }], handles: [] }
}

function verticalLine(drawing: Drawing, projector: Projector): ProjectedDrawing | null {
  const anchor = drawing.anchors[0]
  if (anchor === undefined || anchor.timeNs === null) return null
  const x = projector.x(anchor.timeNs)
  if (!Number.isFinite(x)) return null
  const stroke = strokeOf(drawing.style, projector.palette)
  return {
    id: drawing.id,
    shapes: clippedLine(clipVertical(x, projector.pane), stroke),
    hit: [{ kind: 'VLINE', x }],
    handles: [],
  }
}

function horizontalRay(drawing: Drawing, projector: Projector): ProjectedDrawing | null {
  const points = requirePoints(drawing, projector, 1)
  if (points === null) return null
  const origin = points[0]!
  const stroke = strokeOf(drawing.style, projector.palette)
  const clipped = clipHorizontalRay(origin, projector.pane)
  const caption = clipped === null ? [] : captionOf(drawing, projector, clipped[0], clipped[1])
  return {
    id: drawing.id,
    shapes: [...clippedLine(clipped, stroke), ...caption],
    hit: [{ kind: 'HRAY', origin }],
    handles: [origin],
  }
}

function rectangle(drawing: Drawing, projector: Projector): ProjectedDrawing | null {
  const points = requirePoints(drawing, projector, 2)
  if (points === null) return null
  const [a, b] = points as [Point, Point]
  const stroke = strokeOf(drawing.style, projector.palette)
  const rect = rectOf(a, b)
  const shapes: Shape[] = [
    { kind: 'rect', rect, fill: fillOf(drawing.style, projector.palette, stroke.color), stroke },
  ]
  if (drawing.text !== null && drawing.text !== '') {
    shapes.push(
      labelShape(projector, drawing.style, drawing.text, {
        x: (rect.left + rect.right) / 2,
        y: (rect.top + rect.bottom) / 2,
      }),
    )
  }
  return { id: drawing.id, shapes, hit: [{ kind: 'RECT', a, b, filled: true }], handles: [a, b] }
}

function arrow(drawing: Drawing, projector: Projector): ProjectedDrawing | null {
  const points = requirePoints(drawing, projector, 2)
  if (points === null) return null
  const [a, b] = points as [Point, Point]
  const stroke = strokeOf(drawing.style, projector.palette)
  const shapes: Shape[] = [
    ...clippedLine(clipSegment(a, b, projector.pane), stroke),
    ...captionOf(drawing, projector, a, b),
  ]
  const wings = arrowheadWings(b, a)
  if (wings !== null) {
    shapes.push({ kind: 'arrowhead', tip: b, wings, color: stroke.color, width: stroke.width })
  }
  return { id: drawing.id, shapes, hit: [{ kind: 'SEGMENT', a, b }], handles: [a, b] }
}

function textTool(drawing: Drawing, projector: Projector): ProjectedDrawing | null {
  const points = requirePoints(drawing, projector, 1)
  if (points === null) return null
  const at = points[0]!
  const fontSize = Math.round(clampNumber(drawing.style.font_size, 8, 72, 14))
  const text = drawing.text ?? ''
  const align: TextAlign = 'left'
  const metrics =
    text === ''
      ? { width: 12, height: 12 } // an empty text is still selectable
      : projector.measureText(
          text,
          fontSize,
          drawing.style.bold === true,
          drawing.style.italic === true,
        )
  const box = textRect(at, metrics, align, 0)
  const shapes: Shape[] =
    text === ''
      ? []
      : [
          {
            kind: 'text',
            at,
            text,
            align,
            color: resolveColor(
              drawing.style.text_color,
              projector.palette,
              projector.palette.text,
            ),
            fontSize,
            bold: drawing.style.bold === true,
            italic: drawing.style.italic === true,
            background:
              drawing.style.background_color === undefined
                ? null
                : resolveColor(
                    drawing.style.background_color,
                    projector.palette,
                    projector.palette.textBackground,
                  ),
          },
        ]
  return { id: drawing.id, shapes, hit: [{ kind: 'TEXT', box }], handles: [] }
}

// M7.26-M7.27: the measured figures a range tool shows.
function rangeLines(
  drawing: Drawing,
  projector: Projector,
  wants: { price: boolean; time: boolean },
): string[] {
  const [first, second] = drawing.anchors
  if (first === undefined || second === undefined) return []
  const lines: string[] = []
  if (wants.price && first.price !== null && second.price !== null) {
    const range = priceRange(first.price, second.price, projector.tickSize)
    const percent = range.percent === null ? 'n/a' : `${signed(range.percent)}%`
    const ticks = range.ticks === null ? '' : `, ${signed(range.ticks)} ticks`
    lines.push(`${signed(range.delta)} (${percent}${ticks})`)
  }
  if (wants.time && first.timeNs !== null && second.timeNs !== null) {
    const span = elapsed(first.timeNs, second.timeNs)
    const bars = barCountBetween(first.timeNs, second.timeNs, projector.barStartsNs)
    lines.push(`${span.text} · ${bars} bar${Math.abs(bars) === 1 ? '' : 's'}`)
  }
  return lines
}

function stackedLabels(
  projector: Projector,
  style: DrawingStyle,
  lines: string[],
  centre: Point,
): TextShape[] {
  const spacing = 16
  const top = centre.y - ((lines.length - 1) * spacing) / 2
  return lines.map((text, index) =>
    labelShape(projector, style, text, { x: centre.x, y: top + index * spacing }),
  )
}

function rangeTool(
  drawing: Drawing,
  projector: Projector,
  kind: 'PRICE_RANGE' | 'DATE_RANGE' | 'DATE_PRICE_RANGE',
): ProjectedDrawing | null {
  const points = requirePoints(drawing, projector, 2)
  if (points === null) return null
  const [a, b] = points as [Point, Point]
  const { palette, pane } = projector
  const first = drawing.anchors[0]!
  const second = drawing.anchors[1]!
  const rising =
    first.price !== null && second.price !== null
      ? Number(second.price) >= Number(first.price)
      : true
  const base = kind === 'DATE_RANGE' ? palette.line : rising ? palette.up : palette.down
  const stroke = strokeOf(drawing.style, palette, base)
  const shapes: Shape[] = []
  let handleRect: Rect
  if (kind === 'DATE_RANGE') {
    // a vertical band across the whole pane between the two times
    handleRect = {
      left: Math.min(a.x, b.x),
      right: Math.max(a.x, b.x),
      top: pane.top,
      bottom: pane.bottom,
    }
    shapes.push({
      kind: 'rect',
      rect: handleRect,
      fill: fillOf(drawing.style, palette, base, 0.1),
      stroke: null,
    })
    shapes.push(line({ x: a.x, y: pane.top }, { x: a.x, y: pane.bottom }, stroke))
    shapes.push(line({ x: b.x, y: pane.top }, { x: b.x, y: pane.bottom }, stroke))
  } else {
    handleRect = rectOf(a, b)
    shapes.push({
      kind: 'rect',
      rect: handleRect,
      fill: fillOf(drawing.style, palette, base, 0.12),
      stroke,
    })
    if (kind === 'PRICE_RANGE') {
      const middle = (a.x + b.x) / 2
      const tail = { x: middle, y: a.y }
      const tip = { x: middle, y: b.y }
      shapes.push(line(tail, tip, stroke))
      const wings = arrowheadWings(tip, tail)
      if (wings !== null) {
        shapes.push({ kind: 'arrowhead', tip, wings, color: stroke.color, width: stroke.width })
      }
    }
  }
  const lines = rangeLines(drawing, projector, {
    price: kind !== 'DATE_RANGE',
    time: kind !== 'PRICE_RANGE',
  })
  const centre: Point = {
    x: (handleRect.left + handleRect.right) / 2,
    y: kind === 'DATE_RANGE' ? pane.top + 16 : (handleRect.top + handleRect.bottom) / 2,
  }
  shapes.push(...stackedLabels(projector, drawing.style, lines, centre))
  const hit: Geometry[] =
    kind === 'DATE_RANGE'
      ? [
          { kind: 'VLINE', x: a.x },
          { kind: 'VLINE', x: b.x },
          { kind: 'RECT', a: { x: a.x, y: pane.top }, b: { x: b.x, y: pane.bottom }, filled: true },
        ]
      : [{ kind: 'RECT', a, b, filled: true }]
  return { id: drawing.id, shapes, hit, handles: [a, b] }
}

function levelLines(
  drawing: Drawing,
  options: GeometryOptions,
  projector: Projector,
  computed: readonly ComputedLevel[],
  levels: readonly FibLevel[],
  span: { left: number; right: number },
): { shapes: Shape[]; hit: Geometry[] } {
  const { palette, pane } = projector
  const left = options.extendLeft ? pane.left : span.left
  const right = options.extendRight ? pane.right : span.right
  const shapes: Shape[] = []
  const hit: Geometry[] = []
  for (const entry of computed) {
    const level = levels[entry.index]
    if (level === undefined || !entry.visible) continue
    const y = projector.y(entry.price)
    if (y === null || y < pane.top || y > pane.bottom) continue
    const stroke: StrokeStyle = {
      color: resolveColor(level.colorToken, palette, palette.fib),
      width: Math.round(clampNumber(level.lineWidth, 1, 10, 1)),
      dash: dashOf(level.lineStyle),
    }
    shapes.push(line({ x: left, y }, { x: right, y }, stroke))
    const text = levelLabel(level, entry, {
      showRatio: true,
      showPercent: false,
      showPrice: true,
      pricePrecision: projector.pricePrecision,
    })
    shapes.push({
      ...labelShape(projector, drawing.style, text, { x: left + 4, y: y - 9 }, 'left'),
      color: stroke.color,
      background: null,
    })
    hit.push({ kind: 'SEGMENT', a: { x: left, y }, b: { x: right, y } })
  }
  return { shapes, hit }
}

function fibonacci(
  drawing: Drawing,
  options: GeometryOptions,
  projector: Projector,
  extension: boolean,
): ProjectedDrawing | null {
  const count = extension ? 3 : 2
  const points = requirePoints(drawing, projector, count)
  if (points === null) return null
  const prices = drawing.anchors.slice(0, count).map((anchor) => anchor.price)
  if (prices.some((price) => price === null)) return null
  const [p0, p1, p2] = prices as string[]
  const levels =
    options.levels ??
    defaultLevels(extension ? DEFAULT_EXTENSION_RATIOS : DEFAULT_RETRACEMENT_RATIOS)
  let computed: ComputedLevel[]
  try {
    computed = extension
      ? computeExtension(p0!, p1!, p2!, levels)
      : computeRetracement({
          p0: p0!,
          p1: p1!,
          reverse: options.reverse,
          mode: resolveFibMode(options.mode, false),
          levels,
        })
  } catch {
    // the log formula needs positive prices; never crash a chart over one bad drawing
    computed = extension
      ? computeExtension(p0!, p1!, p2!, levels)
      : computeRetracement({ p0: p0!, p1: p1!, reverse: options.reverse, mode: 'LINEAR', levels })
  }
  const xs = points.map((point) => point.x)
  const { shapes, hit } = levelLines(drawing, options, projector, computed, levels, {
    left: Math.min(...xs),
    right: Math.max(...xs),
  })
  const guide: StrokeStyle = { color: projector.palette.fib, width: 1, dash: [3, 3] }
  const guides: Shape[] = points.slice(1).map((point, index) => line(points[index]!, point, guide))
  for (let index = 1; index < points.length; index += 1) {
    hit.push({ kind: 'SEGMENT', a: points[index - 1]!, b: points[index]! })
  }
  return { id: drawing.id, shapes: [...guides, ...shapes], hit, handles: points }
}

// Returns null when the drawing cannot be placed yet (its price scale is not ready, or it lacks an
// anchor the tool needs): it is skipped for this frame, never guessed at and never deleted.
export function projectDrawing(
  drawing: Drawing,
  options: GeometryOptions,
  projector: Projector,
): ProjectedDrawing | null {
  switch (drawing.tool) {
    case 'TREND_LINE':
      return trendLike(drawing, options, projector, false)
    case 'RAY':
      return trendLike(drawing, options, projector, true)
    case 'HORIZONTAL_RAY':
      return horizontalRay(drawing, projector)
    case 'HORIZONTAL_LINE':
      return horizontalLine(drawing, projector)
    case 'VERTICAL_LINE':
      return verticalLine(drawing, projector)
    case 'RECTANGLE':
      return rectangle(drawing, projector)
    case 'ARROW':
      return arrow(drawing, projector)
    case 'TEXT':
      return textTool(drawing, projector)
    case 'PRICE_RANGE':
    case 'DATE_RANGE':
    case 'DATE_PRICE_RANGE':
      return rangeTool(drawing, projector, drawing.tool)
    case 'FIB_RETRACEMENT':
      return fibonacci(drawing, options, projector, false)
    case 'FIB_EXTENSION':
      return fibonacci(drawing, options, projector, true)
  }
}
