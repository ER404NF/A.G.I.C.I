import { describe, expect, it } from 'vitest'
import type { ChartLifecycleState } from './chart.types'
import { transition, type ChartEvent } from './chart-state'

function run(start: ChartLifecycleState, ...events: ChartEvent[]): ChartLifecycleState {
  return events.reduce<ChartLifecycleState>((state, event) => transition(state, event).state, start)
}

describe('chart lifecycle', () => {
  it('walks mount -> load -> live', () => {
    expect(
      run(
        'UNINITIALIZED',
        { type: 'MOUNT' },
        { type: 'LOAD_START' },
        { type: 'LOAD_OK', live: true, gaps: false },
      ),
    ).toBe('READY_LIVE')
  })

  it('picks the ready state from what the load found', () => {
    const load = (live: boolean, gaps: boolean, reference?: boolean): ChartLifecycleState =>
      run(
        'MOUNTED_EMPTY',
        { type: 'LOAD_START' },
        { type: 'LOAD_OK', live, gaps, ...(reference ? { reference } : {}) },
      )
    expect(load(false, false)).toBe('READY_HISTORICAL')
    expect(load(true, true)).toBe('PARTIAL_WITH_GAPS')
    expect(load(false, false, true)).toBe('READY_REFERENCE')
  })

  it('errors and retries', () => {
    expect(run('LOADING_INITIAL', { type: 'LOAD_FAILED' })).toBe('ERROR')
    expect(run('ERROR', { type: 'RETRY' })).toBe('LOADING_INITIAL')
  })

  it('follows the user between live and historical views', () => {
    expect(run('READY_LIVE', { type: 'GO_HISTORICAL' })).toBe('READY_HISTORICAL')
    expect(run('READY_HISTORICAL', { type: 'GO_LIVE' })).toBe('READY_LIVE')
    expect(run('PARTIAL_WITH_GAPS', { type: 'GO_HISTORICAL' })).toBe('PARTIAL_WITH_GAPS')
  })

  it('degrades and recovers a source without losing what was loaded', () => {
    expect(run('READY_LIVE', { type: 'SOURCE_DEGRADED' })).toBe('SOURCE_DEGRADED')
    expect(run('SOURCE_DEGRADED', { type: 'SOURCE_RECOVERED', live: true, gaps: true })).toBe(
      'PARTIAL_WITH_GAPS',
    )
    expect(transition('READY_REFERENCE', { type: 'SOURCE_DEGRADED' }).legal).toBe(false)
  })

  it('a switch reloads from any mounted state', () => {
    expect(run('READY_LIVE', { type: 'LOAD_START' })).toBe('LOADING_INITIAL')
    expect(run('ERROR', { type: 'LOAD_START' })).toBe('LOADING_INITIAL')
  })

  it('DESTROYED is terminal', () => {
    expect(run('READY_LIVE', { type: 'DESTROY' })).toBe('DESTROYED')
    const after = transition('DESTROYED', { type: 'LOAD_START' })
    expect(after).toEqual({ state: 'DESTROYED', legal: false })
  })

  it('an illegal event is reported and changes nothing (it never throws in the UI)', () => {
    expect(transition('UNINITIALIZED', { type: 'LOAD_START' })).toEqual({
      state: 'UNINITIALIZED',
      legal: false,
    })
    expect(transition('READY_LIVE', { type: 'MOUNT' }).legal).toBe(false)
    expect(transition('READY_LIVE', { type: 'LOAD_OK', live: true, gaps: false }).legal).toBe(false)
  })
})
