import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { acquireSystemSocket, systemSocketListenerCount } from './shared-system-socket'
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
    this.onclose?.()
  }
  emit(envelope: WSEnvelope): void {
    this.onmessage?.({ data: JSON.stringify(envelope) } as MessageEvent<string>)
  }
  serverDrops(): void {
    this.onclose?.()
  }
}

function envelope(type: string, payload: Record<string, unknown> = {}): WSEnvelope {
  return { version: 1, type, event_id: 'e', occurred_at: '2026-01-01T00:00:00Z', payload }
}

beforeEach(() => {
  MockWebSocket.instances = []
  vi.stubGlobal('WebSocket', MockWebSocket)
  vi.useFakeTimers()
  vi.spyOn(Math, 'random').mockReturnValue(1)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('the tab’s one system socket', () => {
  it('opens one connection however many listeners there are, and delivers to all of them', () => {
    const seen: string[] = []
    const releaseA = acquireSystemSocket((m) => seen.push(`a:${m.type}`))
    const releaseB = acquireSystemSocket((m) => seen.push(`b:${m.type}`))
    expect(MockWebSocket.instances).toHaveLength(1)
    expect(MockWebSocket.instances[0]?.url).toMatch(/\/api\/v1\/ws\/system$/)
    expect(systemSocketListenerCount()).toBe(2)
    MockWebSocket.instances[0]?.emit(envelope('market_event.created'))
    expect(seen).toEqual(['a:market_event.created', 'b:market_event.created'])
    releaseA()
    releaseB()
  })

  it('closes the connection when the last listener leaves and opens a fresh one for the next', () => {
    const releaseA = acquireSystemSocket(() => {})
    const releaseB = acquireSystemSocket(() => {})
    releaseA()
    expect(MockWebSocket.instances[0]?.closed).toBe(false) // B still listens
    releaseB()
    expect(MockWebSocket.instances[0]?.closed).toBe(true)
    expect(systemSocketListenerCount()).toBe(0)
    const releaseC = acquireSystemSocket(() => {})
    expect(MockWebSocket.instances).toHaveLength(2)
    releaseC()
  })

  it('leaving twice does not close a connection somebody else is still using', () => {
    const releaseA = acquireSystemSocket(() => {})
    const releaseB = acquireSystemSocket(() => {})
    releaseA()
    releaseA()
    expect(MockWebSocket.instances[0]?.closed).toBe(false)
    expect(systemSocketListenerCount()).toBe(1)
    releaseB()
  })

  it('hands a listener that joins late the hello it missed, and only the hello', () => {
    const early: string[] = []
    const releaseA = acquireSystemSocket((m) => early.push(m.type))
    MockWebSocket.instances[0]?.emit(envelope('system.hello', { connection_id: 'c1' }))
    MockWebSocket.instances[0]?.emit(envelope('market_event.created'))
    const late: WSEnvelope[] = []
    const releaseB = acquireSystemSocket((m) => late.push(m))
    expect(late.map((m) => m.type)).toEqual(['system.hello'])
    expect(late[0]?.payload.connection_id).toBe('c1')
    releaseA()
    releaseB()
  })

  it('tells every listener about the new hello when the connection comes back', () => {
    const seen: string[] = []
    const release = acquireSystemSocket((m) => seen.push(m.type))
    const first = MockWebSocket.instances[0]
    first?.emit(envelope('system.hello'))
    first?.serverDrops()
    vi.advanceTimersByTime(1000) // the reconnect policy's first delay, at its jittered maximum
    expect(MockWebSocket.instances).toHaveLength(2)
    MockWebSocket.instances[1]?.emit(envelope('system.hello'))
    expect(seen).toEqual(['system.hello', 'system.hello'])
    release()
  })

  it('stops delivering to a listener that left', () => {
    const seen: string[] = []
    const stay = acquireSystemSocket(() => {})
    const leave = acquireSystemSocket((m) => seen.push(m.type))
    leave()
    MockWebSocket.instances[0]?.emit(envelope('system.heartbeat'))
    expect(seen).toEqual([])
    stay()
  })
})
