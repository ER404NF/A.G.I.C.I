import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { systemSocketUrl } from '../../api/use-system-socket'
import type { WSEnvelope } from '../../api/websocket'
import { SystemSocketPanel } from './SystemSocketPanel'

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
    this.onmessage?.({
      data: JSON.stringify(envelope),
    } as MessageEvent<string>)
  }
}

function envelope(type: string, payload: Record<string, unknown> = {}): WSEnvelope {
  return {
    version: 1,
    type,
    event_id: 'e',
    occurred_at: '2026-01-01T00:00:00Z',
    payload,
  }
}

describe('SystemSocketPanel', () => {
  beforeEach(() => {
    MockWebSocket.instances = []
    vi.stubGlobal('WebSocket', MockWebSocket)
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('connects to the system channel and shows the hello (protocol version)', () => {
    render(<SystemSocketPanel />)
    expect(screen.getByTestId('ws-hello').textContent).toBe('Connecting…')
    expect(MockWebSocket.instances[0]?.url).toMatch(/^ws:\/\/.+\/api\/v1\/ws\/system$/)

    act(() => MockWebSocket.instances[0]?.emit(envelope('system.hello', { connection_id: 'c-1' })))
    expect(screen.getByTestId('ws-hello').textContent).toContain('protocol v1')
    expect(screen.getByTestId('ws-hello').textContent).toContain('c-1')

    act(() => MockWebSocket.instances[0]?.emit(envelope('system.heartbeat')))
    expect(screen.getByTestId('ws-last').textContent).toBe('Last message: system.heartbeat')
    expect(screen.getByTestId('ws-hello').textContent).toContain('c-1') // hello is kept
  })

  it('closes the socket when unmounted', () => {
    const { unmount } = render(<SystemSocketPanel />)
    unmount()
    expect(MockWebSocket.instances[0]?.closed).toBe(true)
  })
})

describe('systemSocketUrl', () => {
  it('maps http(s) origins to ws(s)', () => {
    expect(systemSocketUrl('http://127.0.0.1:5173')).toBe('ws://127.0.0.1:5173/api/v1/ws/system')
    expect(systemSocketUrl('https://app.example')).toBe('wss://app.example/api/v1/ws/system')
  })
})
