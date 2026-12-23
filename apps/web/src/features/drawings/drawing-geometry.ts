// M7.10-M7.12, M7.18-M7.24, M7.63-M7.67, M7.78: deterministic pixel geometry for drawings. Pure
// functions over points and rectangles: line clipping (Liang-Barsky), ray clipping, rectangle
// normalisation, constrained angles, arrowheads and geometric hit testing. Hit testing is NEVER done
// with canvas colour picking; tolerances are CSS pixels (never scaled by the device pixel ratio).
import type { HitResult, Point, PointerKind, Rect } from './drawing.types'

// -- tolerances (M7.11-M7.12) ---------------------------------------------------------------------
const TOLERANCE_PX: Readonly<Record<PointerKind, number>> = { mouse: 6, pen: 8, touch: 14 }
// The interactive radius around a handle; the VISIBLE handle is smaller (8-10 px diameter), touch
// gets an interactive target of at least 20 px across.
const HANDLE_RADIUS_PX: Readonly<Record<PointerKind, number>> = { mouse: 6, pen: 8, touch: 10 }
export const VISIBLE_HANDLE_DIAMETER_PX = 9
export const ARROWHEAD_SIZE_PX = 10 // constant on screen at any zoom (M7.66)

export function tolerancePx(kind: PointerKind): number {
  return TOLERANCE_PX[kind]
}

export function handleRadiusPx(kind: PointerKind): number {
  return HANDLE_RADIUS_PX[kind]
}

// -- basic ------------------------------------------------------------------------------------------
export function distance(a: Point, b: Point): number {
  return Math.hypot(a.x - b.x, a.y - b.y)
}

export function sameRectPoint(a: Point, b: Point): boolean {
  return a.x === b.x && a.y === b.y
}

// Distance from p to the SEGMENT a-b (clamped at both ends).
export function distanceToSegment(p: Point, a: Point, b: Point): number {
  const dx = b.x - a.x
  const dy = b.y - a.y
  const lengthSquared = dx * dx + dy * dy
  if (lengthSquared === 0) return distance(p, a)
  const t = Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / lengthSquared))
  return distance(p, { x: a.x + t * dx, y: a.y + t * dy })
}

// Distance from p to the RAY starting at a and passing through b (t >= 0 only).
export function distanceToRay(p: Point, a: Point, b: Point): number {
  const dx = b.x - a.x
  const dy = b.y - a.y
  const lengthSquared = dx * dx + dy * dy
  if (lengthSquared === 0) return distance(p, a)
  const t = Math.max(0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / lengthSquared)
  return distance(p, { x: a.x + t * dx, y: a.y + t * dy })
}

// -- clipping (M7.63-M7.65) ------------------------------------------------------------------------
// Liang-Barsky over the parameter t of A + t(B - A). `tMin`/`tMax` choose the primitive: a segment
// is [0, 1], a ray [0, +inf), an infinite line (-inf, +inf). Returns the visible piece or null.
function clipParametric(
  a: Point,
  b: Point,
  rect: Rect,
  tMin: number,
  tMax: number,
): [Point, Point] | null {
  const dx = b.x - a.x
  const dy = b.y - a.y
  let t0 = tMin
  let t1 = tMax
  const edges: [number, number][] = [
    [-dx, a.x - rect.left],
    [dx, rect.right - a.x],
    [-dy, a.y - rect.top],
    [dy, rect.bottom - a.y],
  ]
  for (const [p, q] of edges) {
    if (p === 0) {
      if (q < 0) return null // parallel to this edge and outside it
      continue
    }
    const r = q / p
    if (p < 0) {
      if (r > t1) return null
      if (r > t0) t0 = r
    } else {
      if (r < t0) return null
      if (r < t1) t1 = r
    }
  }
  if (t0 > t1) return null
  return [
    { x: a.x + t0 * dx, y: a.y + t0 * dy },
    { x: a.x + t1 * dx, y: a.y + t1 * dy },
  ]
}

export function clipSegment(a: Point, b: Point, rect: Rect): [Point, Point] | null {
  return clipParametric(a, b, rect, 0, 1)
}

// A ray from `origin` through `through`. A zero-length direction is invalid (M7.19): null.
export function clipRay(origin: Point, through: Point, rect: Rect): [Point, Point] | null {
  if (origin.x === through.x && origin.y === through.y) return null
  return clipParametric(origin, through, rect, 0, Number.POSITIVE_INFINITY)
}

export function clipLine(a: Point, b: Point, rect: Rect): [Point, Point] | null {
  if (a.x === b.x && a.y === b.y) return null
  return clipParametric(a, b, rect, Number.NEGATIVE_INFINITY, Number.POSITIVE_INFINITY)
}

// Horizontal line: the entire pane width (M7.21); null when it is above or below the pane.
export function clipHorizontal(y: number, rect: Rect): [Point, Point] | null {
  if (y < rect.top || y > rect.bottom) return null
  return [
    { x: rect.left, y },
    { x: rect.right, y },
  ]
}

// Vertical line: the entire pane height (M7.22).
export function clipVertical(x: number, rect: Rect): [Point, Point] | null {
  if (x < rect.left || x > rect.right) return null
  return [
    { x, y: rect.top },
    { x, y: rect.bottom },
  ]
}

// Horizontal ray: from the origin to the right edge (M7.20).
export function clipHorizontalRay(origin: Point, rect: Rect): [Point, Point] | null {
  if (origin.y < rect.top || origin.y > rect.bottom || origin.x > rect.right) return null
  return [
    { x: Math.max(origin.x, rect.left), y: origin.y },
    { x: rect.right, y: origin.y },
  ]
}

export function intersectRects(a: Rect, b: Rect): Rect | null {
  const left = Math.max(a.left, b.left)
  const top = Math.max(a.top, b.top)
  const right = Math.min(a.right, b.right)
  const bottom = Math.min(a.bottom, b.bottom)
  return left <= right && top <= bottom ? { left, top, right, bottom } : null
}

// -- rectangle (M7.23) and constraints (M7.18) -----------------------------------------------------
// Rendering uses the normalised rectangle; the ORIGINAL anchors keep their identity for handles.
export function normalizeRect(a: Point, b: Point): Rect {
  return {
    left: Math.min(a.x, b.x),
    top: Math.min(a.y, b.y),
    right: Math.max(a.x, b.x),
    bottom: Math.max(a.y, b.y),
  }
}

// Shift while drawing a rectangle: a screen-space square anchored at `anchor`, following the
// pointer's quadrant and the larger of its two extents. A UI constraint only.
export function constrainSquare(anchor: Point, pointer: Point): Point {
  const dx = pointer.x - anchor.x
  const dy = pointer.y - anchor.y
  const side = Math.max(Math.abs(dx), Math.abs(dy))
  return { x: anchor.x + Math.sign(dx || 1) * side, y: anchor.y + Math.sign(dy || 1) * side }
}

// Shift while drawing a line: snap the screen-space angle to the nearest of 0, 45 and 90 degrees
// (and their reflections), keeping the pointer's distance from the origin.
export function constrainAngle(
  origin: Point,
  pointer: Point,
  angles: readonly number[] = [0, 45, 90],
): Point {
  const dx = pointer.x - origin.x
  const dy = pointer.y - origin.y
  const length = Math.hypot(dx, dy)
  if (length === 0) return pointer
  const degrees = (Math.atan2(dy, dx) * 180) / Math.PI // -180..180
  const magnitude = Math.abs(degrees)
  // candidate angles mirrored to the whole circle: a, 180 - a
  const candidates = angles.flatMap((angle) => [angle, 180 - angle])
  let best = candidates[0] ?? 0
  for (const candidate of candidates) {
    if (Math.abs(candidate - magnitude) < Math.abs(best - magnitude)) best = candidate
  }
  const radians = (Math.sign(degrees || 1) * best * Math.PI) / 180
  return { x: origin.x + length * Math.cos(radians), y: origin.y + length * Math.sin(radians) }
}

// -- arrowhead (M7.66) ------------------------------------------------------------------------------
// Two wing points for an arrowhead whose TIP is `tip`, pointing away from `from`. The size is a
// screen constant, so the head stays legible at any zoom and no market dimension is persisted.
export function arrowheadWings(
  tip: Point,
  from: Point,
  size: number = ARROWHEAD_SIZE_PX,
): [Point, Point] | null {
  const dx = tip.x - from.x
  const dy = tip.y - from.y
  const length = Math.hypot(dx, dy)
  if (length === 0) return null
  const ux = dx / length
  const uy = dy / length
  const angle = (28 * Math.PI) / 180
  const rotate = (sign: number): Point => {
    const cos = Math.cos(angle)
    const sin = Math.sin(sign * angle)
    return {
      x: tip.x - size * (ux * cos - uy * sin),
      y: tip.y - size * (ux * sin + uy * cos),
    }
  }
  return [rotate(1), rotate(-1)]
}

// -- hit testing (M7.10) ---------------------------------------------------------------------------
export type Geometry =
  | { kind: 'SEGMENT'; a: Point; b: Point }
  | { kind: 'RAY'; a: Point; b: Point }
  | { kind: 'HLINE'; y: number }
  | { kind: 'VLINE'; x: number }
  | { kind: 'HRAY'; origin: Point }
  | { kind: 'RECT'; a: Point; b: Point; filled: boolean }
  | { kind: 'TEXT'; box: Rect } // the measured text rectangle; padding is added here

export const TEXT_HIT_PADDING_PX = 4

function handlesOf(geometry: Geometry): Point[] {
  switch (geometry.kind) {
    case 'SEGMENT':
    case 'RAY':
    case 'RECT':
      return [geometry.a, geometry.b]
    case 'HRAY':
      return [geometry.origin]
    default:
      return [] // whole-pane lines and text are moved by their body
  }
}

// Handles win over the body (M7.120 #15): a click on an anchor grabs the anchor, not the object.
// Every handle is tested first, nearest one wins when two overlap.
export function hitTest(
  geometry: Geometry,
  point: Point,
  pointer: PointerKind,
  selected: boolean,
): HitResult {
  if (selected) {
    const radius = handleRadiusPx(pointer)
    let best: { index: number; d: number } | null = null
    handlesOf(geometry).forEach((handle, index) => {
      const d = distance(point, handle)
      if (d <= radius && (best === null || d < best.d)) best = { index, d }
    })
    if (best !== null) return { kind: 'HANDLE', index: (best as { index: number }).index }
  }
  const tolerance = tolerancePx(pointer)
  switch (geometry.kind) {
    case 'SEGMENT':
      return distanceToSegment(point, geometry.a, geometry.b) <= tolerance
        ? { kind: 'BODY' }
        : { kind: 'NONE' }
    case 'RAY':
      return distanceToRay(point, geometry.a, geometry.b) <= tolerance
        ? { kind: 'BODY' }
        : { kind: 'NONE' }
    case 'HLINE':
      return Math.abs(point.y - geometry.y) <= tolerance ? { kind: 'BODY' } : { kind: 'NONE' }
    case 'VLINE':
      return Math.abs(point.x - geometry.x) <= tolerance ? { kind: 'BODY' } : { kind: 'NONE' }
    case 'HRAY':
      return point.x >= geometry.origin.x - tolerance &&
        Math.abs(point.y - geometry.origin.y) <= tolerance
        ? { kind: 'BODY' }
        : { kind: 'NONE' }
    case 'RECT': {
      const r = normalizeRect(geometry.a, geometry.b)
      const inside =
        point.x >= r.left && point.x <= r.right && point.y >= r.top && point.y <= r.bottom
      if (geometry.filled && inside) return { kind: 'BODY' }
      const nearX = point.x >= r.left - tolerance && point.x <= r.right + tolerance
      const nearY = point.y >= r.top - tolerance && point.y <= r.bottom + tolerance
      const onVerticalEdge =
        nearY &&
        (Math.abs(point.x - r.left) <= tolerance || Math.abs(point.x - r.right) <= tolerance)
      const onHorizontalEdge =
        nearX &&
        (Math.abs(point.y - r.top) <= tolerance || Math.abs(point.y - r.bottom) <= tolerance)
      return onVerticalEdge || onHorizontalEdge ? { kind: 'BODY' } : { kind: 'NONE' }
    }
    case 'TEXT': {
      const pad = TEXT_HIT_PADDING_PX
      const b = geometry.box
      return point.x >= b.left - pad &&
        point.x <= b.right + pad &&
        point.y >= b.top - pad &&
        point.y <= b.bottom + pad
        ? { kind: 'LABEL' }
        : { kind: 'NONE' }
    }
  }
}

export interface HitCandidate {
  id: string
  zIndex: number
  hidden: boolean
  selected: boolean
  geometry: Geometry
}

// M7.109: a cheap screen-space coarse bound built once for a painted frame. It is deliberately a
// superset of the exact hit area: false positives continue to `hitTest`; false negatives are never
// allowed. Touch uses the widest tolerance, so one index safely serves mouse, pen and touch.
export function hitBounds(
  geometry: Geometry,
  pane: Rect,
  pointer: PointerKind = 'touch',
): Rect | null {
  let visible: Rect | null
  switch (geometry.kind) {
    case 'SEGMENT':
    case 'RAY': {
      const clipped =
        geometry.kind === 'SEGMENT'
          ? clipSegment(geometry.a, geometry.b, pane)
          : clipRay(geometry.a, geometry.b, pane)
      visible = clipped === null ? null : normalizeRect(clipped[0], clipped[1])
      break
    }
    case 'HLINE': {
      const clipped = clipHorizontal(geometry.y, pane)
      visible = clipped === null ? null : normalizeRect(clipped[0], clipped[1])
      break
    }
    case 'VLINE': {
      const clipped = clipVertical(geometry.x, pane)
      visible = clipped === null ? null : normalizeRect(clipped[0], clipped[1])
      break
    }
    case 'HRAY': {
      const clipped = clipHorizontalRay(geometry.origin, pane)
      visible = clipped === null ? null : normalizeRect(clipped[0], clipped[1])
      break
    }
    case 'RECT':
      visible = intersectRects(normalizeRect(geometry.a, geometry.b), pane)
      break
    case 'TEXT':
      visible = intersectRects(geometry.box, pane)
      break
  }
  if (visible === null) return null
  const padding = geometry.kind === 'TEXT' ? TEXT_HIT_PADDING_PX : tolerancePx(pointer)
  return {
    left: visible.left - padding,
    top: visible.top - padding,
    right: visible.right + padding,
    bottom: visible.bottom + padding,
  }
}

// M7.78, M7.120 #25-26: topmost first (highest z-index wins; ties: later in the list is on top);
// hidden drawings are neither drawn nor hit.
export function topmostHit(
  candidates: readonly HitCandidate[],
  point: Point,
  pointer: PointerKind,
): { id: string; hit: HitResult } | null {
  const ordered = candidates
    .map((candidate, order) => ({ candidate, order }))
    .filter(({ candidate }) => !candidate.hidden)
    .sort((a, b) => b.candidate.zIndex - a.candidate.zIndex || b.order - a.order)
  for (const { candidate } of ordered) {
    const hit = hitTest(candidate.geometry, point, pointer, candidate.selected)
    if (hit.kind !== 'NONE') return { id: candidate.id, hit }
  }
  return null
}

// M7.61, M7.110: is any part of the geometry inside the pane? Used to cull rendering and hit
// testing; an object is never DELETED for being off-screen.
export function isVisibleIn(geometry: Geometry, pane: Rect): boolean {
  switch (geometry.kind) {
    case 'SEGMENT':
      return clipSegment(geometry.a, geometry.b, pane) !== null
    case 'RAY':
      return clipRay(geometry.a, geometry.b, pane) !== null
    case 'HLINE':
      return clipHorizontal(geometry.y, pane) !== null
    case 'VLINE':
      return clipVertical(geometry.x, pane) !== null
    case 'HRAY':
      return clipHorizontalRay(geometry.origin, pane) !== null
    case 'RECT':
      return intersectRects(normalizeRect(geometry.a, geometry.b), pane) !== null
    case 'TEXT':
      return intersectRects(geometry.box, pane) !== null
  }
}
