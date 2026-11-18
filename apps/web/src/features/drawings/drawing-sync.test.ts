import { describe, expect, it } from 'vitest'
import type { WSEnvelope } from '../../api/websocket'
import { decideSyncAction, parseSyncEvent, type SyncContext, type SyncEvent } from './drawing-sync'

function envelope(type: string, payload: Record<string, unknown>): WSEnvelope {
  return { version: 1, type, event_id: 'e', occurred_at: '2026-03-01T00:00:00Z', payload }
}

const changed = (over: Record<string, unknown> = {}): WSEnvelope =>
  envelope('drawing.changed', {
    drawing_id: 'd1',
    instrument_id: 'i1',
    version: 5,
    operation: 'UPDATE',
    ...over,
  })

describe('parseSyncEvent (M7.87)', () => {
  it('reads a drawing change and a resync request', () => {
    expect(parseSyncEvent(changed())).toEqual({
      kind: 'DRAWING_CHANGED',
      drawingId: 'd1',
      instrumentId: 'i1',
      version: 5,
      operation: 'UPDATE',
    })
    expect(parseSyncEvent(envelope('system.resync', {}))).toEqual({ kind: 'RESYNC' })
  })

  it('ignores other envelopes and malformed drawing events instead of guessing', () => {
    expect(parseSyncEvent(envelope('system.heartbeat', {}))).toBeNull()
    for (const bad of [
      { drawing_id: 5 },
      { instrument_id: null },
      { version: '5' },
      { version: 1.5 },
      { operation: 'EXPLODE' },
    ]) {
      expect(parseSyncEvent(changed(bad))).toBeNull()
    }
  })
})

describe('decideSyncAction (M7.74, M7.87)', () => {
  const event = (
    over: Partial<Extract<SyncEvent, { kind: 'DRAWING_CHANGED' }>> = {},
  ): SyncEvent => ({
    kind: 'DRAWING_CHANGED',
    drawingId: 'd1',
    instrumentId: 'i1',
    version: 5,
    operation: 'UPDATE',
    ...over,
  })
  const context = (over: Partial<SyncContext> = {}): SyncContext => ({
    instrumentId: 'i1',
    localVersions: new Map([['d1', 4]]),
    dirtyDrawingIds: new Set(),
    ...over,
  })

  it('refetches a newer remote version and drops the stale undo entries', () => {
    expect(decideSyncAction(event(), context())).toEqual({
      kind: 'REFETCH_DRAWING',
      drawingId: 'd1',
      invalidateUndo: true,
    })
  })

  it('ignores the echo of our own save and any older event', () => {
    expect(decideSyncAction(event({ version: 4 }), context())).toEqual({ kind: 'IGNORE' })
    expect(decideSyncAction(event({ version: 2 }), context())).toEqual({ kind: 'IGNORE' })
  })

  it('ignores a drawing on another instrument', () => {
    expect(decideSyncAction(event({ instrumentId: 'i2' }), context())).toEqual({ kind: 'IGNORE' })
  })

  it('fetches a drawing this tab has never seen, without touching undo', () => {
    expect(
      decideSyncAction(
        event({ operation: 'CREATE', version: 1 }),
        context({ localVersions: new Map() }),
      ),
    ).toEqual({
      kind: 'REFETCH_DRAWING',
      drawingId: 'd1',
      invalidateUndo: false,
    })
  })

  it('removes a deleted drawing, but ignores the deletion of one it never had', () => {
    expect(decideSyncAction(event({ operation: 'DELETE' }), context())).toEqual({
      kind: 'REMOVE_DRAWING',
      drawingId: 'd1',
      invalidateUndo: true,
    })
    expect(
      decideSyncAction(event({ operation: 'DELETE' }), context({ localVersions: new Map() })),
    ).toEqual({ kind: 'IGNORE' })
  })

  it('does not stop for local unsaved edits: the next save meets the 409 path', () => {
    const action = decideSyncAction(event(), context({ dirtyDrawingIds: new Set(['d1']) }))
    expect(action.kind).toBe('REFETCH_DRAWING')
  })

  it('a resync refetches everything', () => {
    expect(decideSyncAction({ kind: 'RESYNC' }, context())).toEqual({ kind: 'REFETCH_ALL' })
  })
})
