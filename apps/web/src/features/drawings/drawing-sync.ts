// M7.87, M7.74: what to do when the system socket reports a drawing change. Pure. The message carries
// ids and a version, never drawing content, so the only correct reaction is to refetch the canonical
// object; this decides whether that is needed at all and which local state it invalidates.
import type { WSEnvelope } from '../../api/websocket'

export type DrawingOperation = 'CREATE' | 'UPDATE' | 'DELETE'

export type SyncEvent =
  | {
      kind: 'DRAWING_CHANGED'
      drawingId: string
      instrumentId: string
      version: number
      operation: DrawingOperation
    }
  | { kind: 'RESYNC' } // this socket fell behind: refetch everything, patch nothing

const OPERATIONS: ReadonlySet<string> = new Set(['CREATE', 'UPDATE', 'DELETE'])

// Returns null for any envelope that is not a well-formed drawing event (they are ignored, never
// guessed at).
export function parseSyncEvent(envelope: WSEnvelope): SyncEvent | null {
  if (envelope.type === 'system.resync') return { kind: 'RESYNC' }
  if (envelope.type !== 'drawing.changed') return null
  const { drawing_id: id, instrument_id: instrument, version, operation } = envelope.payload
  if (
    typeof id !== 'string' ||
    typeof instrument !== 'string' ||
    typeof version !== 'number' ||
    !Number.isInteger(version) ||
    typeof operation !== 'string' ||
    !OPERATIONS.has(operation)
  ) {
    return null
  }
  return {
    kind: 'DRAWING_CHANGED',
    drawingId: id,
    instrumentId: instrument,
    version,
    operation: operation as DrawingOperation,
  }
}

export type SyncAction =
  | { kind: 'IGNORE' }
  | { kind: 'REFETCH_ALL' }
  | { kind: 'REFETCH_DRAWING'; drawingId: string; invalidateUndo: boolean }
  | { kind: 'REMOVE_DRAWING'; drawingId: string; invalidateUndo: boolean }

export interface SyncContext {
  instrumentId: string // the chart's current instrument
  localVersions: ReadonlyMap<string, number> // drawing id -> the version this tab holds
  dirtyDrawingIds: ReadonlySet<string> // drawings with unsaved local edits
}

// A change to our own save arrives back as an event with the version we already hold: ignore it.
// Anything newer than what we hold means another tab or device wrote: refetch, and drop any local
// undo entries for that object (M7.74) because they rest on a stale version. A drawing on another
// instrument is not on this chart.
export function decideSyncAction(event: SyncEvent, context: SyncContext): SyncAction {
  if (event.kind === 'RESYNC') return { kind: 'REFETCH_ALL' }
  if (event.instrumentId !== context.instrumentId) return { kind: 'IGNORE' }
  const held = context.localVersions.get(event.drawingId)
  if (held !== undefined && event.version <= held) return { kind: 'IGNORE' }
  if (held === undefined && event.operation === 'DELETE') return { kind: 'IGNORE' }
  // Local unsaved edits do not stop the reaction: the next save will conflict (409) and the
  // autosave machine handles that. Undo entries are invalidated either way.
  const invalidateUndo = held !== undefined || context.dirtyDrawingIds.has(event.drawingId)
  if (event.operation === 'DELETE') {
    return { kind: 'REMOVE_DRAWING', drawingId: event.drawingId, invalidateUndo }
  }
  return { kind: 'REFETCH_DRAWING', drawingId: event.drawingId, invalidateUndo }
}
