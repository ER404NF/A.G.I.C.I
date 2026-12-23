// M7.72-M7.74, M7.76-M7.78: the undo/redo command model, z-order, clone and the internal clipboard.
// Every command is a set of before/after snapshots, so applying or reverting one is total and
// symmetrical whatever the gesture was; one user gesture is exactly one command.
import type { Drawing, DrawingAnchor } from './drawing.types'

export type CommandKind =
  | 'CREATE'
  | 'DELETE'
  | 'MOVE'
  | 'RESIZE'
  | 'STYLE_CHANGE'
  | 'TEXT_CHANGE'
  | 'LOCK_CHANGE'
  | 'VISIBILITY_CHANGE'
  | 'SCOPE_CHANGE'
  | 'FIB_LEVEL_CHANGE'
  | 'REORDER'

export interface DrawingChange {
  id: string
  before: Drawing | null // null = did not exist
  after: Drawing | null // null = does not exist
  beforeGeometryOptions?: Record<string, unknown>
  afterGeometryOptions?: Record<string, unknown>
}

export interface DrawingCommand {
  kind: CommandKind
  changes: readonly DrawingChange[]
}

export const MAX_UNDO = 100 // M7.73

function replace(list: readonly Drawing[], id: string, value: Drawing | null): Drawing[] {
  // replace in place so undo restores the original array order, not just the same members
  if (value === null) return list.filter((drawing) => drawing.id !== id)
  const exists = list.some((drawing) => drawing.id === id)
  return exists ? list.map((drawing) => (drawing.id === id ? value : drawing)) : [...list, value]
}

export function applyCommand(list: readonly Drawing[], command: DrawingCommand): Drawing[] {
  return command.changes.reduce((acc, change) => replace(acc, change.id, change.after), [...list])
}

export function revertCommand(list: readonly Drawing[], command: DrawingCommand): Drawing[] {
  return command.changes.reduce((acc, change) => replace(acc, change.id, change.before), [...list])
}

export function createCommand(drawing: Drawing): DrawingCommand {
  return { kind: 'CREATE', changes: [{ id: drawing.id, before: null, after: drawing }] }
}

export function deleteCommand(drawing: Drawing): DrawingCommand {
  return { kind: 'DELETE', changes: [{ id: drawing.id, before: drawing, after: null }] }
}

export function editCommand(kind: CommandKind, before: Drawing, after: Drawing): DrawingCommand {
  return { kind, changes: [{ id: before.id, before, after }] }
}

export function fibLevelCommand(
  before: Drawing,
  after: Drawing,
  beforeGeometryOptions: Record<string, unknown>,
  afterGeometryOptions: Record<string, unknown>,
): DrawingCommand {
  return {
    kind: 'FIB_LEVEL_CHANGE',
    changes: [
      {
        id: before.id,
        before,
        after,
        beforeGeometryOptions,
        afterGeometryOptions,
      },
    ],
  }
}

// Session-local, bounded history. `undo` and `redo` return the new list plus the command so the
// caller can PERSIST the mutation after it succeeds (M7.73) and roll back if it does not.
export class DrawingHistory {
  private undoStack: DrawingCommand[] = []
  private redoStack: DrawingCommand[] = []

  get undoDepth(): number {
    return this.undoStack.length
  }

  get redoDepth(): number {
    return this.redoStack.length
  }

  push(command: DrawingCommand): void {
    this.undoStack.push(command)
    if (this.undoStack.length > MAX_UNDO) this.undoStack.shift()
    this.redoStack = [] // a new gesture invalidates the redo branch
  }

  undo(list: readonly Drawing[]): { list: Drawing[]; command: DrawingCommand } | null {
    const command = this.undoStack.pop()
    if (command === undefined) return null
    this.redoStack.push(command)
    return { list: revertCommand(list, command), command }
  }

  redo(list: readonly Drawing[]): { list: Drawing[]; command: DrawingCommand } | null {
    const command = this.redoStack.pop()
    if (command === undefined) return null
    this.undoStack.push(command)
    return { list: applyCommand(list, command), command }
  }

  // M7.74: another tab or device changed this drawing (a version conflict). Any command that touches
  // it now rests on a stale assumption, so it is dropped; the caller refetches the object and tells
  // the user. A remote edit is never overwritten by an older local undo.
  invalidate(drawingId: string): number {
    const before = this.undoStack.length + this.redoStack.length
    const keep = (command: DrawingCommand): boolean =>
      !command.changes.some((change) => change.id === drawingId)
    this.undoStack = this.undoStack.filter(keep)
    this.redoStack = this.redoStack.filter(keep)
    return before - (this.undoStack.length + this.redoStack.length)
  }

  // CREATE always receives a server-assigned id. Recreating an object while redoing CREATE or
  // undoing DELETE therefore changes its identity; every older/newer command for that same logical
  // object must follow the new id or a later undo would target the deleted incarnation.
  remapId(from: string, to: string): void {
    if (from === to) return
    const remapDrawing = (drawing: Drawing | null): Drawing | null =>
      drawing === null || drawing.id !== from ? drawing : { ...drawing, id: to }
    const remapCommand = (command: DrawingCommand): DrawingCommand => ({
      ...command,
      changes: command.changes.map((change) =>
        change.id === from
          ? {
              ...change,
              id: to,
              before: remapDrawing(change.before),
              after: remapDrawing(change.after),
            }
          : change,
      ),
    })
    this.undoStack = this.undoStack.map(remapCommand)
    this.redoStack = this.redoStack.map(remapCommand)
  }

  clear(): void {
    this.undoStack = []
    this.redoStack = []
  }
}

// -- z-order (M7.78) ----------------------------------------------------------------------------
export type ZMove = 'FORWARD' | 'BACKWARD' | 'FRONT' | 'BACK'

// Stable rendering order: z_index, then drawing_id (created_at is server-side and equal ids never
// occur, so this is total).
export function renderOrder(list: readonly Drawing[]): Drawing[] {
  return [...list].sort((a, b) => a.zIndex - b.zIndex || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0))
}

// Returns a REORDER command that renumbers z_index densely, or null when the move changes nothing
// (already at that end) or the drawing is unknown.
export function reorderCommand(
  list: readonly Drawing[],
  id: string,
  move: ZMove,
): DrawingCommand | null {
  const ordered = renderOrder(list)
  const from = ordered.findIndex((drawing) => drawing.id === id)
  if (from === -1) return null
  const target = {
    FORWARD: Math.min(from + 1, ordered.length - 1),
    BACKWARD: Math.max(from - 1, 0),
    FRONT: ordered.length - 1,
    BACK: 0,
  }[move]
  if (target === from) return null
  const moved = [...ordered]
  const [item] = moved.splice(from, 1)
  moved.splice(target, 0, item!)
  const changes: DrawingChange[] = []
  moved.forEach((drawing, index) => {
    if (drawing.zIndex !== index) {
      changes.push({ id: drawing.id, before: drawing, after: { ...drawing, zIndex: index } })
    }
  })
  return changes.length === 0 ? null : { kind: 'REORDER', changes }
}

// -- clone (M7.76) ------------------------------------------------------------------------------
// A duplicate is a new object: new id, on top, unlocked, version reset. The caller decides any
// offset by passing `shift` (Ctrl/Cmd-drag supplies one; the menu/shortcut fallback passes none).
export function cloneDrawing(
  source: Drawing,
  newId: string,
  list: readonly Drawing[],
  shift?: (anchor: DrawingAnchor) => DrawingAnchor,
): Drawing {
  const top = list.reduce((max, drawing) => Math.max(max, drawing.zIndex), -1)
  return {
    ...source,
    id: newId,
    anchors: source.anchors.map((anchor) => (shift ? shift(anchor) : { ...anchor })),
    style: { ...source.style },
    visibleTimeframes: source.visibleTimeframes === null ? null : [...source.visibleTimeframes],
    locked: false,
    zIndex: top + 1,
    version: 1,
  }
}

// -- clipboard (M7.77) --------------------------------------------------------------------------
export const CLIPBOARD_SCHEMA_VERSION = 1

interface ClipboardAnchor {
  timeNs: string | null
  logicalBarKey: string | null
  price: string | null
  paneRole: string
}

export interface ClipboardPayload {
  schema_version: number
  instrument_id: string
  drawing: {
    tool: Drawing['tool']
    anchors: ClipboardAnchor[]
    style: Drawing['style']
    visibleTimeframes: number[] | null
    text: string | null
  }
}

// Only geometry, style and text are copied: no owner, no ids, no account data.
export function copyToClipboard(drawing: Drawing, instrumentId: string): string {
  const payload: ClipboardPayload = {
    schema_version: CLIPBOARD_SCHEMA_VERSION,
    instrument_id: instrumentId,
    drawing: {
      tool: drawing.tool,
      anchors: drawing.anchors.map((a) => ({
        timeNs: a.timeNs === null ? null : a.timeNs.toString(),
        logicalBarKey: a.logicalBarKey,
        price: a.price,
        paneRole: a.paneRole,
      })),
      style: drawing.style,
      visibleTimeframes: drawing.visibleTimeframes,
      text: drawing.text,
    },
  }
  return JSON.stringify(payload)
}

export type PasteResult =
  | { ok: true; drawing: Omit<Drawing, 'id' | 'zIndex' | 'version'> }
  | { ok: false; reason: 'INVALID' | 'UNSUPPORTED_VERSION' | 'DIFFERENT_INSTRUMENT' }

// Pasting onto a different instrument is rejected by default (M7.77).
export function pasteFromClipboard(text: string, currentInstrumentId: string): PasteResult {
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    return { ok: false, reason: 'INVALID' }
  }
  if (typeof parsed !== 'object' || parsed === null) return { ok: false, reason: 'INVALID' }
  const payload = parsed as Partial<ClipboardPayload>
  if (payload.schema_version !== CLIPBOARD_SCHEMA_VERSION) {
    return { ok: false, reason: 'UNSUPPORTED_VERSION' }
  }
  const drawing = payload.drawing
  if (
    typeof payload.instrument_id !== 'string' ||
    drawing === undefined ||
    typeof drawing.tool !== 'string' ||
    !Array.isArray(drawing.anchors)
  ) {
    return { ok: false, reason: 'INVALID' }
  }
  if (payload.instrument_id !== currentInstrumentId) {
    return { ok: false, reason: 'DIFFERENT_INSTRUMENT' }
  }
  try {
    const anchors = drawing.anchors.map((a): DrawingAnchor => ({
      timeNs: a.timeNs === null ? null : BigInt(a.timeNs),
      logicalBarKey: a.logicalBarKey,
      price: a.price,
      paneRole: a.paneRole,
    }))
    return {
      ok: true,
      drawing: {
        tool: drawing.tool,
        anchors,
        style: drawing.style ?? {},
        locked: false,
        hidden: false,
        visibleTimeframes: drawing.visibleTimeframes ?? null,
        text: drawing.text ?? null,
      },
    }
  } catch {
    return { ok: false, reason: 'INVALID' }
  }
}
