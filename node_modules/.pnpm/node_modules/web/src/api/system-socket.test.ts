import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { SystemSocket, type WSEnvelope } from './websocket'

// jsdom has no native `WebSocket` implementation, so `SystemSocket`
// (unlike the pure `delayForAttempt` math in websocket.test.ts) needs
// a real mock to exercise its actual open/close/reconnect state
// machine — flagged as a known gap in the previous batch's evidence
// entry, closed here.
class MockWebSocket {
  static instances: MockWebSocket[] = []

  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onmessage: ((event: MessageEvent<string>) => void) | null = null
  readonly url: string

  constructor(url: string) {
    this.url = url
    MockWebSocket.instances.push(this)
  }

  close(): void {
    this.onclose?.()
  }

  // Test-only helpers simulating the server side — `SystemSocket`
  // never calls these itself.
  simulateOpen(): void {
    this.onopen?.()
  }

  simulateMessage(envelope: WSEnvelope): void {
    this.onmessage?.({
      data: JSON.stringify(envelope),
    } as MessageEvent<string>)
  }

  simulateServerInitiatedClose(): void {
    this.onclose?.()
  }
}

beforeEach(() => {
  MockWebSocket.instances = []
  vi.stubGlobal('WebSocket', MockWebSocket)
  vi.useFakeTimers()
  // Force `delayForAttempt`'s jitter to its maximum (capped * 1.0),
  // so reconnect timing is exactly predictable instead of a range.
  vi.spyOn(Math, 'random').mockReturnValue(1)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('SystemSocket', () => {
  it('opens a WebSocket to the given URL on connect()', () => {
    const socket = new SystemSocket('ws://localhost/api/v1/ws/system')
    socket.connect()
    expect(MockWebSocket.instances).toHaveLength(1)
    expect(MockWebSocket.instances[0]?.url).toBe('ws://localhost/api/v1/ws/system')
  })

  it('dispatches parsed messages to registered listeners', () => {
    const socket = new SystemSocket('ws://localhost/api/v1/ws/system')
    socket.connect()
    const received: WSEnvelope[] = []
    socket.onMessage((envelope) => received.push(envelope))

    const envelope: WSEnvelope = {
      version: 1,
      type: 'system.hello',
      event_id: 'evt-1',
      occurred_at: '2026-09-14T00:00:00Z',
      payload: { connection_id: 'conn-1' },
    }
    MockWebSocket.instances[0]?.simulateMessage(envelope)

    expect(received).toEqual([envelope])
  })

  it('onMessage returns an unsubscribe function that actually stops delivery', () => {
    const socket = new SystemSocket('ws://localhost/api/v1/ws/system')
    socket.connect()
    const received: WSEnvelope[] = []
    const unsubscribe = socket.onMessage((envelope) => received.push(envelope))
    unsubscribe()

    MockWebSocket.instances[0]?.simulateMessage({
      version: 1,
      type: 'system.hello',
      event_id: 'evt-1',
      occurred_at: '2026-09-14T00:00:00Z',
      payload: {},
    })

    expect(received).toHaveLength(0)
  })

  it('does not reconnect after an explicit close()', () => {
    const socket = new SystemSocket('ws://localhost/api/v1/ws/system')
    socket.connect()
    socket.close()

    vi.advanceTimersByTime(60_000)

    expect(MockWebSocket.instances).toHaveLength(1)
  })

  it('reconnects after a server-initiated close, honoring the backoff delay', () => {
    const socket = new SystemSocket('ws://localhost/api/v1/ws/system')
    socket.connect()

    MockWebSocket.instances[0]?.simulateServerInitiatedClose()

    // Attempt 0's delay is exactly 500ms with jitter forced to 1.0 —
    // must not reconnect before that elapses.
    vi.advanceTimersByTime(499)
    expect(MockWebSocket.instances).toHaveLength(1)

    vi.advanceTimersByTime(1)
    expect(MockWebSocket.instances).toHaveLength(2)
  })

  it('escalates the backoff delay across consecutive server-initiated closes', () => {
    const socket = new SystemSocket('ws://localhost/api/v1/ws/system')
    socket.connect()

    MockWebSocket.instances[0]?.simulateServerInitiatedClose()
    vi.advanceTimersByTime(500) // attempt 0 -> reconnect #2
    expect(MockWebSocket.instances).toHaveLength(2)

    MockWebSocket.instances[1]?.simulateServerInitiatedClose()
    // Attempt 1's delay is 1000ms — reconnecting at 500ms again (the
    // attempt-0 delay) would be a real regression: the attempt counter
    // not actually escalating.
    vi.advanceTimersByTime(500)
    expect(MockWebSocket.instances).toHaveLength(2)
    vi.advanceTimersByTime(500)
    expect(MockWebSocket.instances).toHaveLength(3)
  })

  it('close() cancels a pending reconnect timer, not just future ones', () => {
    const socket = new SystemSocket('ws://localhost/api/v1/ws/system')
    socket.connect()

    // A server-initiated close schedules a reconnect timer (attempt
    // 0, 500ms) — close() while that timer is still pending must
    // cancel it, not just flip closedByCaller and let it fire anyway.
    MockWebSocket.instances[0]?.simulateServerInitiatedClose()
    socket.close()

    vi.advanceTimersByTime(60_000)

    expect(MockWebSocket.instances).toHaveLength(1)
  })

  it('close() cancels a pending stability timer', () => {
    const socket = new SystemSocket('ws://localhost/api/v1/ws/system')
    socket.connect()
    MockWebSocket.instances[0]?.simulateOpen()

    // A stability timer (5s) is now pending — close() before it fires
    // must cancel it too.
    socket.close()

    vi.advanceTimersByTime(60_000)

    // No further reconnect activity of any kind after close().
    expect(MockWebSocket.instances).toHaveLength(1)
  })

  it('resets the attempt counter to 0 after a stable connection', () => {
    const socket = new SystemSocket('ws://localhost/api/v1/ws/system')
    socket.connect()

    // First disconnect/reconnect cycle — escalates the attempt count
    // to 1.
    MockWebSocket.instances[0]?.simulateServerInitiatedClose()
    vi.advanceTimersByTime(500)
    expect(MockWebSocket.instances).toHaveLength(2)

    // The new connection stays open past the 5s stability window —
    // the attempt counter must reset to 0.
    MockWebSocket.instances[1]?.simulateOpen()
    vi.advanceTimersByTime(5000)

    MockWebSocket.instances[1]?.simulateServerInitiatedClose()
    // If the reset worked, this reconnect uses attempt 0's 500ms
    // delay again, not attempt 2's 2000ms.
    vi.advanceTimersByTime(500)
    expect(MockWebSocket.instances).toHaveLength(3)
  })
})
