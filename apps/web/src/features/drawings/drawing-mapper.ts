// M7.80-M7.83: the boundary between the API's JSON and the in-memory drawing model. Times cross the
// wire as decimal STRINGS of canonical UTC nanoseconds (they exceed 2^53) and become bigint here;
// prices stay exact decimal strings. Nothing pixel-shaped is ever sent.
import type { components } from '../../api/schema'
import type { Drawing, DrawingAnchor, DrawingStyle, DrawingTool, SnapSource } from './drawing.types'
import { DRAWING_TOOLS } from './drawing.types'
import type { DrawingScope, DrawingVisibility } from './drawing-visibility'
import { ALWAYS_VISIBLE } from './drawing-visibility'

export type DrawingDto = components['schemas']['DrawingOut']
export type DrawingCreateBody = components['schemas']['DrawingCreate']

type AnchorDto = Record<string, unknown>

// Everything the server stores about a drawing that the interaction model does not need to know.
export interface PersistedDrawing {
  drawing: Drawing
  instrumentId: string
  scope: DrawingScope
  layoutId: string | null
  chartSlotId: string | null
  priceBasis: string
  visibility: DrawingVisibility
  geometryOptions: Record<string, unknown>
}

const TOOL_SET: ReadonlySet<string> = new Set(DRAWING_TOOLS)
const SCOPES: ReadonlySet<string> = new Set(['CHART', 'LAYOUT_SYMBOL', 'GLOBAL_SYMBOL'])

function isTool(value: string): value is DrawingTool {
  return TOOL_SET.has(value)
}

const SNAP_SOURCES: ReadonlySet<string> = new Set([
  'OHLC_OPEN',
  'OHLC_HIGH',
  'OHLC_LOW',
  'OHLC_CLOSE',
  'INDICATOR',
  'FREE',
])

function isSnapSource(value: unknown): value is SnapSource {
  return typeof value === 'string' && SNAP_SOURCES.has(value)
}

function anchorFromDto(raw: AnchorDto): DrawingAnchor {
  const time = raw.time_ns
  const price = raw.price
  const key = raw.logical_bar_key
  const instance = raw.snap_source_instance_id
  const anchor: DrawingAnchor = {
    timeNs: typeof time === 'string' ? BigInt(time) : null,
    logicalBarKey: typeof key === 'string' ? key : null,
    price: typeof price === 'string' ? price : null,
    paneRole: typeof raw.pane_role === 'string' ? raw.pane_role : 'PRICE',
    snapSourceInstanceId: typeof instance === 'string' ? instance : null,
  }
  if (isSnapSource(raw.snap_source)) anchor.snapSource = raw.snap_source
  return anchor
}

export function anchorToDto(anchor: DrawingAnchor): AnchorDto {
  const dto: AnchorDto = {
    time_ns: anchor.timeNs === null ? null : anchor.timeNs.toString(),
    price: anchor.price,
    logical_bar_key: anchor.logicalBarKey,
    pane_role: anchor.paneRole,
  }
  // M7.49: an unsnapped (FREE) anchor sends neither field — the server already defaults a missing
  // `snap_source` to FREE, and `snap_source_instance_id` is only ever meaningful for an INDICATOR snap.
  if (anchor.snapSource !== undefined && anchor.snapSource !== 'FREE') {
    dto.snap_source = anchor.snapSource
    if (anchor.snapSourceInstanceId !== undefined && anchor.snapSourceInstanceId !== null) {
      dto.snap_source_instance_id = anchor.snapSourceInstanceId
    }
  }
  return dto
}

function visibilityFromDto(raw: Record<string, unknown>): DrawingVisibility {
  const number = (value: unknown): number | null => (typeof value === 'number' ? value : null)
  const list = raw.explicit_timeframes
  return {
    minTimeframeSeconds: number(raw.min_timeframe_seconds),
    maxTimeframeSeconds: number(raw.max_timeframe_seconds),
    explicitTimeframes: Array.isArray(list) ? list.filter((v) => typeof v === 'number') : null,
  }
}

export function visibilityToDto(policy: DrawingVisibility): Record<string, unknown> {
  return {
    min_timeframe_seconds: policy.minTimeframeSeconds,
    max_timeframe_seconds: policy.maxTimeframeSeconds,
    explicit_timeframes: policy.explicitTimeframes,
  }
}

// Returns null for a drawing whose tool or scope this client does not know (a newer server): it is
// skipped rather than guessed at.
export function fromDto(dto: DrawingDto): PersistedDrawing | null {
  if (!isTool(dto.drawing_type) || !SCOPES.has(dto.scope)) return null
  const visibility = visibilityFromDto(dto.visibility)
  const drawing: Drawing = {
    id: dto.drawing_id,
    tool: dto.drawing_type,
    anchors: dto.anchors.map(anchorFromDto),
    style: dto.style as DrawingStyle,
    locked: dto.locked,
    hidden: dto.hidden,
    visibleTimeframes: visibility.explicitTimeframes,
    zIndex: dto.z_index,
    text: dto.text,
    version: dto.version,
  }
  return {
    drawing,
    instrumentId: dto.instrument_id,
    scope: dto.scope as DrawingScope,
    layoutId: dto.layout_id,
    chartSlotId: dto.chart_slot_id,
    priceBasis: dto.price_basis,
    visibility,
    geometryOptions: dto.geometry_options,
  }
}

export interface CreateInput {
  instrumentId: string
  drawing: Pick<Drawing, 'tool' | 'anchors' | 'style' | 'text' | 'locked' | 'hidden'>
  scope: DrawingScope
  layoutId: string | null
  chartSlotId: string | null
  priceBasis?: string
  visibility?: DrawingVisibility
  geometryOptions?: Record<string, unknown>
}

export function toCreateBody(input: CreateInput): DrawingCreateBody {
  return {
    instrument_id: input.instrumentId,
    drawing_type: input.drawing.tool,
    scope: input.scope,
    layout_id: input.layoutId,
    chart_slot_id: input.chartSlotId,
    anchors: input.drawing.anchors.map(anchorToDto),
    geometry_options: input.geometryOptions ?? {},
    style: input.drawing.style,
    visibility: visibilityToDto(input.visibility ?? ALWAYS_VISIBLE),
    price_basis: input.priceBasis ?? 'RAW',
    text: input.drawing.text,
    locked: input.drawing.locked,
    hidden: input.drawing.hidden,
  }
}
