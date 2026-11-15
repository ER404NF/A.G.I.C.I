// M7.5-M7.8, M7.15-M7.16, M7.50: the drawing interaction state machine. Every tool goes through
// this one reducer; nothing keeps its own click state. The reducer is pure: it returns the next
// state plus EFFECTS (commit a drawing, discard a draft, revert a drag) that the caller performs, so
// one drag is exactly one commit (one persistence mutation, one undo command) and a cancelled
// gesture leaves no trace.
import type { DrawingAnchor, DrawingTool } from './drawing.types'
import { TOOL_CATALOG } from './drawing-tools'

export type InteractionState =
  | { name: 'IDLE'; keepDrawing: boolean }
  | { name: 'ARMED'; tool: DrawingTool; keepDrawing: boolean }
  | {
      name: 'PLACING'
      tool: DrawingTool
      placed: DrawingAnchor[]
      keepDrawing: boolean
    }
  | { name: 'SELECTED'; id: string; keepDrawing: boolean }
  | {
      name: 'DRAGGING_OBJECT'
      id: string
      start: DrawingAnchor[] // snapshot for pointercancel (revert) and the single undo command
      keepDrawing: boolean
    }
  | {
      name: 'DRAGGING_HANDLE'
      id: string
      handle: number
      start: DrawingAnchor[]
      keepDrawing: boolean
    }
  | { name: 'EDITING_TEXT'; id: string; keepDrawing: boolean }

export type InteractionEvent =
  | { type: 'ARM'; tool: DrawingTool }
  | { type: 'PLACE'; anchor: DrawingAnchor } // a click / tap that places the next point
  | { type: 'ESCAPE' }
  | { type: 'TOOL_SWITCH'; tool: DrawingTool | null }
  | { type: 'INSTRUMENT_SWITCH' }
  | { type: 'SET_KEEP_DRAWING'; value: boolean }
  | { type: 'SELECT'; id: string }
  | { type: 'DESELECT' }
  | { type: 'DRAG_OBJECT_START'; id: string; anchors: DrawingAnchor[]; locked: boolean }
  | {
      type: 'DRAG_HANDLE_START'
      id: string
      handle: number
      anchors: DrawingAnchor[]
      locked: boolean
    }
  | { type: 'DRAG_END' } // pointerup: commit
  | { type: 'POINTER_CANCEL' } // pointercancel / lost capture: revert to the drag-start snapshot
  | { type: 'EDIT_TEXT'; id: string }
  | { type: 'EDIT_TEXT_DONE' }
  | { type: 'DELETE' }

export type Effect =
  | { type: 'COMMIT_DRAWING'; tool: DrawingTool; anchors: DrawingAnchor[] }
  | { type: 'DISCARD_DRAFT' }
  | { type: 'COMMIT_DRAG'; id: string; from: DrawingAnchor[] } // one mutation, one undo command
  | { type: 'REVERT_DRAG'; id: string; to: DrawingAnchor[] }
  | { type: 'DELETE_DRAWING'; id: string }

export interface Transition {
  state: InteractionState
  effects: Effect[]
}

export const INITIAL_STATE: InteractionState = { name: 'IDLE', keepDrawing: false }

function idle(keepDrawing: boolean): InteractionState {
  return { name: 'IDLE', keepDrawing }
}

// What happens after a drawing is committed (M7.8): the same tool stays armed with keep-drawing on,
// otherwise back to the cursor.
function afterCommit(tool: DrawingTool, keepDrawing: boolean): InteractionState {
  return keepDrawing ? { name: 'ARMED', tool, keepDrawing } : idle(keepDrawing)
}

// An uncommitted draft is discarded whenever the gesture is abandoned (M7.7).
function abandon(state: InteractionState, next: InteractionState): Transition {
  const hadDraft = state.name === 'PLACING' && state.placed.length > 0
  return { state: next, effects: hadDraft ? [{ type: 'DISCARD_DRAFT' }] : [] }
}

export function reduce(state: InteractionState, event: InteractionEvent): Transition {
  const keep = state.keepDrawing
  switch (event.type) {
    case 'SET_KEEP_DRAWING':
      return { state: { ...state, keepDrawing: event.value }, effects: [] }

    case 'ARM':
      return abandon(state, { name: 'ARMED', tool: event.tool, keepDrawing: keep })

    case 'TOOL_SWITCH':
      return abandon(
        state,
        event.tool === null ? idle(keep) : { name: 'ARMED', tool: event.tool, keepDrawing: keep },
      )

    case 'INSTRUMENT_SWITCH':
      return abandon(state, idle(keep)) // a draft never survives an instrument change

    case 'ESCAPE':
      // Escape cancels a draft or an armed tool, or deselects; it NEVER deletes a committed drawing.
      if (state.name === 'DRAGGING_OBJECT' || state.name === 'DRAGGING_HANDLE') {
        return {
          state: { name: 'SELECTED', id: state.id, keepDrawing: keep },
          effects: [{ type: 'REVERT_DRAG', id: state.id, to: state.start }],
        }
      }
      if (state.name === 'EDITING_TEXT') {
        return { state: { name: 'SELECTED', id: state.id, keepDrawing: keep }, effects: [] }
      }
      return abandon(state, idle(keep))

    case 'PLACE': {
      if (state.name !== 'ARMED' && state.name !== 'PLACING') return { state, effects: [] }
      const tool = state.tool
      const placed = state.name === 'PLACING' ? [...state.placed, event.anchor] : [event.anchor]
      if (placed.length >= TOOL_CATALOG[tool].placementPoints) {
        return {
          state: afterCommit(tool, keep),
          effects: [{ type: 'COMMIT_DRAWING', tool, anchors: placed }],
        }
      }
      return { state: { name: 'PLACING', tool, placed, keepDrawing: keep }, effects: [] }
    }

    case 'SELECT':
      // selecting while a draft exists abandons it
      return abandon(state, { name: 'SELECTED', id: event.id, keepDrawing: keep })

    case 'DESELECT':
      return { state: idle(keep), effects: [] }

    case 'DRAG_OBJECT_START':
      // a locked object can be selected but never moved (M7.9, M7.50)
      if (event.locked)
        return { state: { name: 'SELECTED', id: event.id, keepDrawing: keep }, effects: [] }
      return {
        state: { name: 'DRAGGING_OBJECT', id: event.id, start: event.anchors, keepDrawing: keep },
        effects: [],
      }

    case 'DRAG_HANDLE_START':
      if (event.locked)
        return { state: { name: 'SELECTED', id: event.id, keepDrawing: keep }, effects: [] }
      return {
        state: {
          name: 'DRAGGING_HANDLE',
          id: event.id,
          handle: event.handle,
          start: event.anchors,
          keepDrawing: keep,
        },
        effects: [],
      }

    case 'DRAG_END':
      if (state.name === 'DRAGGING_OBJECT' || state.name === 'DRAGGING_HANDLE') {
        return {
          state: { name: 'SELECTED', id: state.id, keepDrawing: keep },
          effects: [{ type: 'COMMIT_DRAG', id: state.id, from: state.start }],
        }
      }
      return { state, effects: [] }

    case 'POINTER_CANCEL':
      if (state.name === 'DRAGGING_OBJECT' || state.name === 'DRAGGING_HANDLE') {
        return {
          state: { name: 'SELECTED', id: state.id, keepDrawing: keep },
          effects: [{ type: 'REVERT_DRAG', id: state.id, to: state.start }],
        }
      }
      return abandon(
        state,
        state.name === 'PLACING' ? { name: 'ARMED', tool: state.tool, keepDrawing: keep } : state,
      )

    case 'EDIT_TEXT':
      return { state: { name: 'EDITING_TEXT', id: event.id, keepDrawing: keep }, effects: [] }

    case 'EDIT_TEXT_DONE':
      return state.name === 'EDITING_TEXT'
        ? { state: { name: 'SELECTED', id: state.id, keepDrawing: keep }, effects: [] }
        : { state, effects: [] }

    case 'DELETE':
      if (state.name === 'SELECTED') {
        return { state: idle(keep), effects: [{ type: 'DELETE_DRAWING', id: state.id }] }
      }
      return { state, effects: [] }
  }
}
