import { renderHook, act } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { type ActiveRun, getActiveRun, setActiveRun, useActiveRun } from './active-run'

const RUN: ActiveRun = { runId: 'r1', question: 'What moved?', conversationId: 'c1' }

afterEach(() => setActiveRun(null))

describe('the run being waited for', () => {
  it('starts with none', () => {
    expect(getActiveRun()).toBeNull()
  })

  it('remembers the run it is given, and forgets it when told to', () => {
    setActiveRun(RUN)
    expect(getActiveRun()).toEqual(RUN)
    setActiveRun(null)
    expect(getActiveRun()).toBeNull()
  })

  it('tells a component that shows it when it changes', () => {
    const { result } = renderHook(() => useActiveRun())
    expect(result.current).toBeNull()
    act(() => setActiveRun(RUN))
    expect(result.current).toEqual(RUN)
    act(() => setActiveRun(null))
    expect(result.current).toBeNull()
  })

  it('does not wake anyone when it is set to what it already is', () => {
    let renders = 0
    renderHook(() => {
      renders += 1
      return useActiveRun()
    })
    act(() => setActiveRun(RUN))
    const after = renders
    act(() => setActiveRun(RUN))
    expect(renders).toBe(after)
  })

  it('stops telling a component that has gone', () => {
    let renders = 0
    const { unmount } = renderHook(() => {
      renders += 1
      return useActiveRun()
    })
    unmount()
    const after = renders
    setActiveRun(RUN)
    expect(renders).toBe(after)
  })
})
