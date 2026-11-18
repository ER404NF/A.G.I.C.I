import { SystemSocket, type SystemSocketListener, type WSEnvelope } from './websocket'

export function systemSocketUrl(origin: string = window.location.origin): string {
  return `${origin.replace(/^http/, 'ws')}/api/v1/ws/system`
}

// M9.27: "Do not open one socket per source/instrument." The tab owns ONE `/api/v1/ws/system`
// connection however many parts of the page listen to it (drawings, live events, diagnostics): the
// first listener opens it, the last one closes it, and a listener that joins late is handed the
// `system.hello` it missed so it can tell the connection is up and which protocol it speaks.
interface Shared {
  socket: SystemSocket
  listeners: Set<SystemSocketListener>
  hello: WSEnvelope | null
}

let shared: Shared | null = null

export function acquireSystemSocket(listener: SystemSocketListener): () => void {
  if (shared === null) {
    const created: Shared = {
      socket: new SystemSocket(systemSocketUrl()),
      listeners: new Set(),
      hello: null,
    }
    created.socket.onMessage((envelope) => {
      if (envelope.type === 'system.hello') created.hello = envelope
      for (const each of [...created.listeners]) each(envelope)
    })
    shared = created
    created.socket.connect()
  }
  const held = shared
  held.listeners.add(listener)
  if (held.hello) listener(held.hello)
  return () => {
    held.listeners.delete(listener)
    if (held.listeners.size === 0 && shared === held) {
      held.socket.close()
      shared = null
    }
  }
}

// For tests: how many listeners the tab's one connection has right now (0 means it is closed).
export function systemSocketListenerCount(): number {
  return shared?.listeners.size ?? 0
}
