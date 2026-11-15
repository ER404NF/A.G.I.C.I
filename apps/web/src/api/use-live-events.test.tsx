import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { act, render, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { systemSocketListenerCount } from './shared-system-socket'
import { useLiveEvents } from './use-live-events'
import type { WSEnvelope } from './websocket'

class MockWebSocket {
  static instances: MockWebSocket[] = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onmessage: ((event: MessageEvent<string>) => void) | null = null
  closed = false
  readonly url: string
  constructor(url: string) {
    this.url = url
    MockWebSocket.instances.push(this)
  }
  close(): void {
    this.closed = true
  }
  emit(envelope: WSEnvelope): void {
    this.onmessage?.({ data: JSON.stringify(envelope) } as MessageEvent<string>)
  }
}

function envelope(type: string, payload: Record<string, unknown> = {}): WSEnvelope {
  return { version: 1, type, event_id: 'e', occurred_at: '2026-01-01T00:00:00Z', payload }
}

function Harness() {
  useLiveEvents()
  return null
}

function mount() {
  const client = new QueryClient()
  const invalidate = vi.spyOn(client, 'invalidateQueries')
  const view = render(
    <QueryClientProvider client={client}>
      <Harness />
    </QueryClientProvider>,
  )
  const roots = () => invalidate.mock.calls.map((call) => JSON.stringify(call[0]?.queryKey))
  return { client, view, roots, socket: () => MockWebSocket.instances[0] as MockWebSocket }
}

beforeEach(() => {
  MockWebSocket.instances = []
  vi.stubGlobal('WebSocket', MockWebSocket)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('live events', () => {
  it('makes a list that is on screen fetch again, not just marks it stale', async () => {
    let fetches = 0
    function OnScreen() {
      useLiveEvents()
      useQuery({
        queryKey: ['events', 'feed', ''],
        queryFn: () => ++fetches,
        staleTime: Infinity,
      })
      return null
    }
    render(
      <QueryClientProvider client={new QueryClient()}>
        <OnScreen />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(fetches).toBe(1))
    act(() => MockWebSocket.instances[0]?.emit(envelope('market_event.created')))
    await waitFor(() => expect(fetches).toBe(2))
  })

  it('refetches every list of events and the headlines when an event is created', () => {
    const { roots, socket } = mount()
    act(() => socket().emit(envelope('system.hello')))
    expect(roots()).toEqual([])
    act(() =>
      socket().emit(
        envelope('market_event.created', {
          event_id: 'e1',
          event_type: 'EARNINGS',
          first_observed_at: '2026-01-01T00:00:00Z',
          persisted_at: '2026-01-01T00:00:01Z',
          instrument_ids: ['i1'],
        }),
      ),
    )
    expect(roots()).toEqual(['["events"]', '["news"]'])
  })

  it('refetches when the socket fell behind, and when the connection came back', () => {
    const { roots, socket } = mount()
    act(() => socket().emit(envelope('system.hello')))
    act(() => socket().emit(envelope('system.resync')))
    expect(roots()).toEqual(['["events"]', '["news"]'])
    act(() => socket().emit(envelope('system.hello'))) // a second hello: it reconnected
    expect(roots()).toHaveLength(4)
  })

  it('does nothing for the messages that say nothing about events', () => {
    const { roots, socket } = mount()
    act(() => socket().emit(envelope('system.hello')))
    act(() => socket().emit(envelope('system.heartbeat')))
    act(() => socket().emit(envelope('system.pong')))
    act(() => socket().emit(envelope('drawing.changed', { drawing_id: 'd' })))
    expect(roots()).toEqual([])
  })

  it('does not take the first hello for a reconnection', () => {
    const { roots, socket } = mount()
    act(() => socket().emit(envelope('system.hello')))
    expect(roots()).toEqual([])
  })

  it('shows nothing from the message itself and gives up its place on the socket when unmounted', () => {
    const { client, view, socket } = mount()
    client.setQueryData(['events', 'feed', ''], { pages: [] })
    act(() =>
      socket().emit(envelope('market_event.created', { event_id: 'x', event_type: 'OTHER' })),
    )
    // the cached page is marked stale (refetched on next use), not replaced by anything from the push
    expect(client.getQueryState(['events', 'feed', ''])?.isInvalidated).toBe(true)
    expect(client.getQueryData(['events', 'feed', ''])).toEqual({ pages: [] })
    expect(systemSocketListenerCount()).toBe(1)
    view.unmount()
    expect(systemSocketListenerCount()).toBe(0)
    expect(socket().closed).toBe(true)
  })
})
