// M7.106-M7.107, M7.114: drawing JSON export and strict import. The export carries no user, session
// or account data. The import trusts nothing: schema version, tool, anchors, style, text length and
// instrument are all validated, unknown fields are refused, and nothing in the file is executable.
import { DRAWING_TOOLS, type DrawingAnchor, type DrawingTool } from './drawing.types'
import { validateAnchors } from './drawing-tools'
import { MAX_TEXT_CHARS } from './drawing-text'
import type { PersistedDrawing } from './drawing-mapper'
import { anchorToDto, visibilityToDto } from './drawing-mapper'

export const DRAWING_SCHEMA_VERSION = 1
export const DRAWING_GEOMETRY_VERSION = 1 // bumped only with a migration, never a silent reinterpretation
export const MAX_IMPORT_DRAWINGS = 2000

export interface ExportedDrawing {
  drawing_type: string
  anchors: Record<string, unknown>[]
  geometry_options: Record<string, unknown>
  style: Record<string, unknown>
  visibility: Record<string, unknown>
  text: string | null
  locked: boolean
  hidden: boolean
}

export interface ExportFile {
  schema_version: number
  geometry_version: number
  instrument_id: string
  price_basis: string
  drawings: ExportedDrawing[]
}

export function exportDrawings(
  instrumentId: string,
  priceBasis: string,
  drawings: readonly PersistedDrawing[],
): string {
  const file: ExportFile = {
    schema_version: DRAWING_SCHEMA_VERSION,
    geometry_version: DRAWING_GEOMETRY_VERSION,
    instrument_id: instrumentId,
    price_basis: priceBasis,
    drawings: drawings
      .filter((p) => p.instrumentId === instrumentId && p.priceBasis === priceBasis)
      .map((p) => ({
        drawing_type: p.drawing.tool,
        anchors: p.drawing.anchors.map(anchorToDto),
        geometry_options: p.geometryOptions,
        style: p.drawing.style,
        visibility: visibilityToDto(p.visibility),
        text: p.drawing.text,
        locked: p.drawing.locked,
        hidden: p.drawing.hidden,
      })),
  }
  return JSON.stringify(file, null, 2)
}

export type ImportResult =
  { ok: true; drawings: ExportedDrawing[] } | { ok: false; errors: string[] }

const TOOL_SET: ReadonlySet<string> = new Set(DRAWING_TOOLS)
const TOP_KEYS = new Set([
  'schema_version',
  'geometry_version',
  'instrument_id',
  'price_basis',
  'drawings',
])
const DRAWING_KEYS = new Set([
  'drawing_type',
  'anchors',
  'geometry_options',
  'style',
  'visibility',
  'text',
  'locked',
  'hidden',
])
const STYLE_TYPES: Record<string, 'string' | 'number' | 'boolean'> = {
  color: 'string',
  line_width: 'number',
  line_style: 'string',
  fill_color: 'string',
  fill_opacity: 'number',
  text_color: 'string',
  background_color: 'string',
  font_size: 'number',
  bold: 'boolean',
  italic: 'boolean',
}
const DECIMAL = /^-?\d+(\.\d+)?$/
const NS = /^\d{1,19}$/

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function toAnchor(raw: unknown): DrawingAnchor | string {
  if (!isRecord(raw)) return 'an anchor must be an object'
  const { time_ns: time, price } = raw
  if (time !== null && time !== undefined && (typeof time !== 'string' || !NS.test(time))) {
    return 'time_ns must be a nanosecond string'
  }
  if (
    price !== null &&
    price !== undefined &&
    (typeof price !== 'string' || !DECIMAL.test(price))
  ) {
    return 'price must be a decimal string'
  }
  return {
    timeNs: typeof time === 'string' ? BigInt(time) : null,
    logicalBarKey: typeof raw.logical_bar_key === 'string' ? raw.logical_bar_key : null,
    price: typeof price === 'string' ? price : null,
    paneRole: 'PRICE',
  }
}

// `instrumentId` is the instrument the user is importing INTO: a file for another instrument is
// refused (M7.77's default applies to imports too).
export function parseImport(text: string, instrumentId: string): ImportResult {
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    return { ok: false, errors: ['the file is not valid JSON'] }
  }
  if (!isRecord(parsed)) return { ok: false, errors: ['the file must be a JSON object'] }
  const errors: string[] = []
  for (const key of Object.keys(parsed)) {
    if (!TOP_KEYS.has(key)) errors.push(`unknown field ${JSON.stringify(key)}`)
  }
  if (parsed.schema_version !== DRAWING_SCHEMA_VERSION) {
    return { ok: false, errors: [`unsupported schema_version ${String(parsed.schema_version)}`] }
  }
  if (parsed.geometry_version !== DRAWING_GEOMETRY_VERSION) {
    return {
      ok: false,
      errors: [`unsupported geometry_version ${String(parsed.geometry_version)}`],
    }
  }
  if (parsed.instrument_id !== instrumentId) {
    return { ok: false, errors: ['the file belongs to a different instrument'] }
  }
  if (!Array.isArray(parsed.drawings)) return { ok: false, errors: ['drawings must be a list'] }
  if (parsed.drawings.length > MAX_IMPORT_DRAWINGS) {
    return { ok: false, errors: [`at most ${MAX_IMPORT_DRAWINGS} drawings can be imported`] }
  }

  const accepted: ExportedDrawing[] = []
  parsed.drawings.forEach((raw: unknown, index: number) => {
    const where = `drawing ${index + 1}`
    if (!isRecord(raw)) {
      errors.push(`${where}: must be an object`)
      return
    }
    for (const key of Object.keys(raw)) {
      if (!DRAWING_KEYS.has(key)) errors.push(`${where}: unknown field ${JSON.stringify(key)}`)
    }
    const type = raw.drawing_type
    if (typeof type !== 'string' || !TOOL_SET.has(type)) {
      errors.push(`${where}: unknown drawing type`)
      return
    }
    if (!Array.isArray(raw.anchors)) {
      errors.push(`${where}: anchors must be a list`)
      return
    }
    const anchors: DrawingAnchor[] = []
    for (const item of raw.anchors) {
      const anchor = toAnchor(item)
      if (typeof anchor === 'string') {
        errors.push(`${where}: ${anchor}`)
        return
      }
      anchors.push(anchor)
    }
    const problem = validateAnchors(type as DrawingTool, anchors)
    if (problem !== null) {
      errors.push(`${where}: ${problem}`)
      return
    }
    const text = raw.text ?? null
    if (text !== null && (typeof text !== 'string' || text.length > MAX_TEXT_CHARS)) {
      errors.push(`${where}: text is invalid or too long`)
      return
    }
    const style = raw.style ?? {}
    if (!isRecord(style)) {
      errors.push(`${where}: style must be an object`)
      return
    }
    for (const [key, value] of Object.entries(style)) {
      const expected = STYLE_TYPES[key]
      if (expected === undefined || typeof value !== expected) {
        errors.push(`${where}: style ${JSON.stringify(key)} is not allowed`)
        return
      }
      if (typeof value === 'number' && !Number.isFinite(value)) {
        errors.push(`${where}: style ${JSON.stringify(key)} is not finite`)
        return
      }
    }
    accepted.push({
      drawing_type: type,
      anchors: anchors.map(anchorToDto),
      geometry_options: isRecord(raw.geometry_options) ? raw.geometry_options : {},
      style,
      visibility: isRecord(raw.visibility) ? raw.visibility : {},
      text,
      locked: raw.locked === true,
      hidden: raw.hidden === true,
    })
  })
  return errors.length > 0 ? { ok: false, errors } : { ok: true, drawings: accepted }
}
