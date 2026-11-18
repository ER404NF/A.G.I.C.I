import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import {
  getActiveAiConversation,
  setActiveAiConversation,
  useActiveAiConversation,
} from './active-conversation'

afterEach(() => setActiveAiConversation(null))

describe('the active conversation', () => {
  it('starts empty and holds what it is given', () => {
    expect(getActiveAiConversation()).toBeNull()
    setActiveAiConversation('c1')
    expect(getActiveAiConversation()).toBe('c1')
  })

  it('tells a component when it changes and not when it does not', () => {
    let renders = 0
    const { result } = renderHook(() => {
      renders += 1
      return useActiveAiConversation()
    })
    expect(result.current).toBeNull()
    const before = renders
    act(() => setActiveAiConversation('c2'))
    expect(result.current).toBe('c2')
    const after = renders
    act(() => setActiveAiConversation('c2'))
    expect(renders).toBe(after)
    expect(after).toBeGreaterThan(before)
    act(() => setActiveAiConversation(null))
    expect(result.current).toBeNull()
  })

  it('stops telling a component that has gone away', () => {
    let renders = 0
    const { unmount } = renderHook(() => {
      renders += 1
      return useActiveAiConversation()
    })
    unmount()
    const seen = renders
    act(() => setActiveAiConversation('c3'))
    expect(renders).toBe(seen)
  })
})
