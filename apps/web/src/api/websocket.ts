// M1.14's initial reconnect policy: attempt 1 ~0.5s, attempt 2 ~1s,
// attempt 3 ~2s, attempt 4 ~4s, cap ~15s, jitter, reset after a stable
// connection. These are implementation defaults, not guarantees.
const RECONNECT_BASE_MS = 500
const RECONNECT_CAP_MS = 15000
const STABLE_CONNECTION_MS = 5000

export interface WSEnvelope {
  version: number
  type: string
  event_id: string
  occurred_at: string
  payload: Record<string, unknown>
}

export type SystemSocketListener = (envelope: WSEnvelope) => void

// Exported for direct testing of M1.14's reconnect-policy math —
// `SystemSocket` itself can't be exercised in jsdom (no `WebSocket`
// implementation there) without a mock, and this is the actual policy
// logic the spec cares about.
//
// Continues doubling past the 4th named attempt (0.5s/1s/2s/4s) rather
// than flatlining at 4s — a fixed 4-entry table would never actually
// reach the 15s cap M1.14 names, which defeats the point of having
// one. `500 * 2^attempt` reproduces the named sequence exactly for
// attempts 0-3 (500/1000/2000/4000) and keeps growing until the cap
// takes over.
export function delayForAttempt(attempt: number): number {
  const exponential = RECONNECT_BASE_MS * 2 ** attempt
  const capped = Math.min(exponential, RECONNECT_CAP_MS)
  const jitter = capped * (0.5 + Math.random() * 0.5)
  return jitter
}

// M1.14: `WS /api/v1/ws/system`. Owns reconnect behavior; the backend
// endpoint itself doesn't exist yet (blocked on M1.8.1 auth), so this
// client cannot be exercised against a real server today — it is
// built ahead of that, the same way `api/ws_envelope.py` was on the
// backend.
export class SystemSocket {
  private socket: WebSocket | null = null
  private attempt = 0
  private stableTimer: ReturnType<typeof setTimeout> | null = null
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null
  private closedByCaller = false
  private readonly listeners = new Set<SystemSocketListener>()
  private readonly url: string

  constructor(url: string) {
    this.url = url
  }

  connect(): void {
    this.closedByCaller = false
    this.open()
  }

  close(): void {
    this.closedByCaller = true
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer)
    if (this.stableTimer) clearTimeout(this.stableTimer)
    this.socket?.close()
  }

  onMessage(listener: SystemSocketListener): () => void {
    this.listeners.add(listener)
    return () => this.listeners.delete(listener)
  }

  private open(): void {
    const socket = new WebSocket(this.url)
    this.socket = socket

    socket.onopen = () => {
      this.stableTimer = setTimeout(() => {
        this.attempt = 0
      }, STABLE_CONNECTION_MS)
    }

    socket.onmessage = (event: MessageEvent<string>) => {
      const envelope = JSON.parse(event.data) as WSEnvelope
      for (const listener of this.listeners) listener(envelope)
    }

    socket.onclose = () => {
      if (this.stableTimer) clearTimeout(this.stableTimer)
      if (this.closedByCaller) return
      const delay = delayForAttempt(this.attempt)
      this.attempt += 1
      this.reconnectTimer = setTimeout(() => this.open(), delay)
    }
  }
}
