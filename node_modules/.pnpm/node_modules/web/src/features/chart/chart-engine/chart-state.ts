// M5.123: the chart lifecycle as an explicit transition table (kept separate from the data-request
// state, M5.124). Illegal transitions do not throw inside the UI: they report `legal: false` and
// leave the state unchanged, so a stray event can be logged and tested but never crashes a chart.
import type { ChartLifecycleState } from './chart.types'

export type ChartEvent =
  | { type: 'MOUNT' }
  | { type: 'LOAD_START' }
  | { type: 'LOAD_OK'; live: boolean; gaps: boolean; reference?: boolean }
  | { type: 'LOAD_FAILED' }
  | { type: 'GO_HISTORICAL' } // the user panned away from the latest bar
  | { type: 'GO_LIVE' }
  | { type: 'SOURCE_DEGRADED' }
  | { type: 'SOURCE_RECOVERED'; live: boolean; gaps: boolean }
  | { type: 'RETRY' }
  | { type: 'DESTROY' }

export interface Transition {
  state: ChartLifecycleState
  legal: boolean
}

const READY: readonly ChartLifecycleState[] = [
  'READY_LIVE',
  'READY_HISTORICAL',
  'READY_REFERENCE',
  'PARTIAL_WITH_GAPS',
  'SOURCE_DEGRADED',
]

function readyState(live: boolean, gaps: boolean, reference?: boolean): ChartLifecycleState {
  if (reference) return 'READY_REFERENCE'
  if (gaps) return 'PARTIAL_WITH_GAPS'
  return live ? 'READY_LIVE' : 'READY_HISTORICAL'
}

export function transition(state: ChartLifecycleState, event: ChartEvent): Transition {
  const keep: Transition = { state, legal: false }
  if (state === 'DESTROYED') return keep // terminal
  if (event.type === 'DESTROY') return { state: 'DESTROYED', legal: true }
  switch (event.type) {
    case 'MOUNT':
      return state === 'UNINITIALIZED' ? { state: 'MOUNTED_EMPTY', legal: true } : keep
    case 'LOAD_START':
      // a fresh load from any mounted state (initial, instrument or timeframe switch)
      return state === 'UNINITIALIZED' ? keep : { state: 'LOADING_INITIAL', legal: true }
    case 'LOAD_OK':
      return state === 'LOADING_INITIAL'
        ? { state: readyState(event.live, event.gaps, event.reference), legal: true }
        : keep
    case 'LOAD_FAILED':
      return state === 'LOADING_INITIAL' ? { state: 'ERROR', legal: true } : keep
    case 'RETRY':
      return state === 'ERROR' ? { state: 'LOADING_INITIAL', legal: true } : keep
    case 'GO_HISTORICAL':
      return state === 'READY_LIVE' || state === 'PARTIAL_WITH_GAPS'
        ? { state: state === 'READY_LIVE' ? 'READY_HISTORICAL' : state, legal: true }
        : state === 'READY_HISTORICAL'
          ? { state, legal: true }
          : keep
    case 'GO_LIVE':
      return state === 'READY_HISTORICAL' ? { state: 'READY_LIVE', legal: true } : keep
    case 'SOURCE_DEGRADED':
      return READY.includes(state) && state !== 'READY_REFERENCE'
        ? { state: 'SOURCE_DEGRADED', legal: true }
        : keep
    case 'SOURCE_RECOVERED':
      return state === 'SOURCE_DEGRADED'
        ? { state: readyState(event.live, event.gaps), legal: true }
        : keep
  }
}
