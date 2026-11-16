// M7.88-M7.89: the per-drawing save state machine. Pure: it returns the next state and the effect the
// caller must perform. It never claims "saved" unless the last save really succeeded and nothing
// changed since, and it keeps a network failure (retry, keep the local copy) apart from a version
// conflict (refetch, tell the user, never overwrite the remote edit).
export const TEXT_DEBOUNCE_MS = 600
export const MAX_SAVE_ATTEMPTS = 5
const BACKOFF_BASE_MS = 1000
const BACKOFF_CAP_MS = 30_000

export type SaveStatus = 'CLEAN' | 'DIRTY' | 'SAVING' | 'RETRYING' | 'FAILED' | 'CONFLICT'

export interface SaveState {
  status: SaveStatus
  attempts: number
  dirtyDuringSave: boolean // edited again while a save was in flight
  version: number // the last version the server confirmed
}

export type SaveEvent =
  | { type: 'EDIT'; debounced: boolean } // a committed gesture is not debounced; text typing is
  | { type: 'TIMER_FIRED' }
  | { type: 'SAVE_OK'; version: number }
  | { type: 'NETWORK_ERROR' }
  | { type: 'CONFLICT' }
  | { type: 'REFETCHED'; version: number } // the canonical object was reloaded after a conflict
  | { type: 'RETRY_NOW' } // the user asks again after FAILED

export type SaveEffect =
  { kind: 'SCHEDULE_SAVE'; delayMs: number } | { kind: 'SAVE' } | { kind: 'REFETCH_AND_NOTIFY' }

export interface Transition {
  state: SaveState
  effect: SaveEffect | null
}

export function initialSaveState(version: number): SaveState {
  return { status: 'CLEAN', attempts: 0, dirtyDuringSave: false, version }
}

export function backoffMs(attempt: number): number {
  return Math.min(BACKOFF_BASE_MS * 2 ** Math.max(attempt - 1, 0), BACKOFF_CAP_MS)
}

export function reduceSave(state: SaveState, event: SaveEvent): Transition {
  switch (event.type) {
    case 'EDIT': {
      if (state.status === 'CONFLICT') return { state, effect: null } // blocked until refetched
      if (state.status === 'SAVING') {
        return { state: { ...state, dirtyDuringSave: true }, effect: null }
      }
      return {
        state: { ...state, status: 'DIRTY', attempts: 0 },
        effect: { kind: 'SCHEDULE_SAVE', delayMs: event.debounced ? TEXT_DEBOUNCE_MS : 0 },
      }
    }
    case 'TIMER_FIRED':
      if (state.status === 'DIRTY' || state.status === 'RETRYING') {
        return {
          state: { ...state, status: 'SAVING', dirtyDuringSave: false },
          effect: { kind: 'SAVE' },
        }
      }
      return { state, effect: null }
    case 'SAVE_OK':
      if (state.status !== 'SAVING') return { state, effect: null }
      if (state.dirtyDuringSave) {
        return {
          state: { status: 'DIRTY', attempts: 0, dirtyDuringSave: false, version: event.version },
          effect: { kind: 'SCHEDULE_SAVE', delayMs: 0 },
        }
      }
      return { state: initialSaveState(event.version), effect: null }
    case 'NETWORK_ERROR': {
      if (state.status !== 'SAVING') return { state, effect: null }
      const attempts = state.attempts + 1
      if (attempts >= MAX_SAVE_ATTEMPTS) {
        return { state: { ...state, status: 'FAILED', attempts }, effect: null }
      }
      return {
        state: { ...state, status: 'RETRYING', attempts },
        effect: { kind: 'SCHEDULE_SAVE', delayMs: backoffMs(attempts) },
      }
    }
    case 'CONFLICT':
      return {
        state: { ...state, status: 'CONFLICT', dirtyDuringSave: false },
        effect: { kind: 'REFETCH_AND_NOTIFY' },
      }
    case 'REFETCHED':
      if (state.status !== 'CONFLICT') return { state, effect: null }
      return { state: initialSaveState(event.version), effect: null }
    case 'RETRY_NOW':
      if (state.status !== 'FAILED') return { state, effect: null }
      return {
        state: { ...state, status: 'DIRTY', attempts: 0 },
        effect: { kind: 'SCHEDULE_SAVE', delayMs: 0 },
      }
  }
}

export type SaveIndicator = 'SAVED' | 'UNSAVED' | 'RETRYING' | 'FAILED' | 'CONFLICT'

// What the UI shows. "Saved" is only ever CLEAN.
export function saveIndicator(state: SaveState): SaveIndicator {
  switch (state.status) {
    case 'CLEAN':
      return 'SAVED'
    case 'DIRTY':
    case 'SAVING':
      return 'UNSAVED'
    case 'RETRYING':
      return 'RETRYING'
    case 'FAILED':
      return 'FAILED'
    case 'CONFLICT':
      return 'CONFLICT'
  }
}
