// M7.1-M7.2: the canonical drawing model. Only MARKET coordinates are ever persisted (time and
// price); pixel coordinates exist only while rendering or during a pointer interaction.

export const DRAWING_TOOLS = [
  'TREND_LINE',
  'RAY',
  'HORIZONTAL_RAY',
  'HORIZONTAL_LINE',
  'VERTICAL_LINE',
  'RECTANGLE',
  'ARROW',
  'TEXT',
  'PRICE_RANGE',
  'DATE_RANGE',
  'DATE_PRICE_RANGE',
  'FIB_RETRACEMENT',
  'FIB_EXTENSION',
] as const

export type DrawingTool = (typeof DRAWING_TOOLS)[number]

// A market position. `timeNs` is the canonical UTC nanosecond time (a bigint: it exceeds 2^53);
// `price` is an exact decimal string. Either may be null for tools that ignore that axis
// (a horizontal line has only a price, a vertical line only a time).
// M7.49's own set, inlined here (rather than imported from `drawing-snap.ts`, which already imports
// FROM this file) so the foundational anchor model never depends on the magnet feature built on it.
export type SnapSource =
  'OHLC_OPEN' | 'OHLC_HIGH' | 'OHLC_LOW' | 'OHLC_CLOSE' | 'INDICATOR' | 'FREE'

export interface DrawingAnchor {
  timeNs: bigint | null
  // Optional canonical bar identity for exact reconstruction when display times look duplicated
  // (M7.3); on reload the timestamp stays authoritative unless a valid bar key matches better.
  logicalBarKey: string | null
  price: string | null
  paneRole: string // 'PRICE' for the main pane, otherwise the indicator pane role
  // M7.49: where the price came from if a magnet snapped it when this anchor was last placed or
  // dragged. Kept even if an indicator later recalculates — a stored drawing is never moved because
  // an EMA changed. `undefined` (never sent) and `'FREE'` both mean an unsnapped, freely-placed
  // price; the server already defaults a missing field to FREE, so an unsnapped anchor sends neither.
  snapSource?: SnapSource
  snapSourceInstanceId?: string | null
}

export type DrawingStyle = Record<string, string | number | boolean | null>

export interface Drawing {
  id: string
  tool: DrawingTool
  anchors: DrawingAnchor[]
  style: DrawingStyle
  locked: boolean
  hidden: boolean
  // timeframes (seconds) on which this drawing is visible; null = every timeframe (M7.52)
  visibleTimeframes: number[] | null
  zIndex: number
  text: string | null
  version: number
}

// -- pixel space (interaction and rendering only) -----------------------------------------------
export interface Point {
  x: number
  y: number
}

export interface Rect {
  left: number
  top: number
  right: number
  bottom: number
}

export type PointerKind = 'mouse' | 'pen' | 'touch'

export type HitResult =
  | { kind: 'NONE' }
  | { kind: 'BODY' }
  | { kind: 'HANDLE'; index: number }
  | { kind: 'LABEL' }
  | { kind: 'FIB_LEVEL'; index: number }
