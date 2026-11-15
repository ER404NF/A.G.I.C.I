// M4.130: ONE browser market-data WebSocket per app session, not one per component.
//
// A registry counts listeners per (instrument, channel). The first listener sends `subscribe`,
// the last one sends `unsubscribe`, so a chart and a watchlist both wanting AAPL quotes share one
// underlying subscription. The browser never names a provider or a URL: it sends only an
// instrument id and a channel; the SERVER decides the source and reports it in the ack, and every
// event carries its source and quality so the UI can show it.
//
// Reconnects reuse the system socket's backoff policy. The server forgets subscriptions when a
// socket closes, so every open (re)sends the whole registry.
import { delayForAttempt } from './websocket'

export type MarketChannel = 'bar_1m' | 'quote' | 'trade'

export interface MarketSource {
  provider_id: string
  feed_id: string
  quality: string
}

// Envelopes as the server sends them (see backend `marketdata/bus.py`). Nanosecond timestamps
// and decimals are strings.
export interface MarketEvent {
  type: 'bar' | 'quote' | 'trade'
  instrument_id: string
  provider_id: string
  feed_id: string
  quality: string
  event_time_ns: string
  payload: Record<string, string | number | null>
}

export interface Accepted extends MarketSource {
  instrument_id: string
  channels: string[]
}

export interface Rejected {
  instrument_id: string
  channels: string[]
  reason: string
}

// What the server decided for one subscription. `undefined` until the first ack arrives.
export type SubscriptionOutcome =
  ({ status: 'accepted' } & MarketSource) | { status: 'rejected'; reason: string }

// -- live indicators (M6.130-M6.133): the SAME socket, never a second one ------------------------
export interface LiveIndicatorInstance {
  instance_id: string
  indicator_id: string
  parameters: Record<string, string | number | boolean | null>
}

// What one chart wants calculated live. `chartId` is the chart component's own identity.
export interface LiveIndicatorRequest {
  chartId: string
  instrumentId: string
  timeframe: string
  sessionPolicy: string
  instances: LiveIndicatorInstance[]
}

export interface IndicatorAck {
  type: 'indicator_subscription_ack'
  chart_id: string
  accepted: { instance_id: string }[]
  rejected: { instance_id: string; reason: string }[]
}

export interface IndicatorUpdate {
  type: 'indicator_update'
  chart_id: string
  instance_id: string
  indicator_id: string
  time_ns: string
  calculation_revision: number
  bar_revision: number
  values: Record<string, number | null>
  warmup: boolean
  state: string
}

export interface IndicatorInvalidate {
  type: 'indicator_invalidate'
  chart_id: string
  instance_id: string
  from_time_ns: string
}

// `chart_id` is absent when the whole outbox of a slow browser was dropped.
export interface IndicatorResync {
  type: 'indicator_resync'
  chart_id?: string
  instance_id?: string
  reason: string
}

// Made by this client, not sent by the server: the socket came back and the chart's subscriptions
// were sent again, so anything calculated while it was away must be fetched again.
export interface IndicatorReconnected {
  type: 'indicator_reconnected'
}

export type IndicatorMessage =
  IndicatorAck | IndicatorUpdate | IndicatorInvalidate | IndicatorResync | IndicatorReconnected

export type IndicatorListener = (message: IndicatorMessage) => void

const INDICATOR_TYPES = new Set([
  'indicator_subscription_ack',
  'indicator_update',
  'indicator_invalidate',
  'indicator_resync',
])

interface IndicatorEntry {
  request: LiveIndicatorRequest
  listener: IndicatorListener
}

export type MarketSocketStatus = 'idle' | 'connecting' | 'open' | 'reconnecting'

export type MarketEventListener = (event: MarketEvent) => void

// The kind of event a channel delivers.
const EVENT_CHANNEL: Record<MarketEvent['type'], MarketChannel> = {
  bar: 'bar_1m',
  quote: 'quote',
  trade: 'trade',
}

const OPEN = 1 // WebSocket.OPEN, without depending on the global in non-browser tests
const STABLE_CONNECTION_MS = 5000
// A page that swaps one chart for another must not tear the socket down between them.
const IDLE_CLOSE_MS = 5000

export function marketSocketUrl(origin: string): string {
  return `${origin.replace(/^http/, 'ws')}/api/v1/ws/market-data`
}

function keyOf(instrumentId: string, channel: MarketChannel): string {
  return `${instrumentId}|${channel}`
}

interface Entry {
  instrumentId: string
  channel: MarketChannel
  listeners: Set<MarketEventListener>
  outcome?: SubscriptionOutcome | undefined
}

export class MarketSocket {
  private socket: WebSocket | null = null
  private attempt = 0
  private requestCounter = 0
  private state: MarketSocketStatus = 'idle'
  private stableTimer: ReturnType<typeof setTimeout> | null = null
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null
  private idleTimer: ReturnType<typeof setTimeout> | null = null
  private readonly entries = new Map<string, Entry>()
  private readonly indicators = new Map<string, IndicatorEntry>()
  private openedBefore = false
  private readonly changeListeners = new Set<() => void>()
  private readonly url: string

  constructor(url: string) {
    this.url = url
  }

  get status(): MarketSocketStatus {
    return this.state
  }

  // Number of DISTINCT (instrument, channel) subscriptions the server was asked for.
  get subscriptionCount(): number {
    return this.entries.size
  }

  outcome(instrumentId: string, channel: MarketChannel): SubscriptionOutcome | undefined {
    return this.entries.get(keyOf(instrumentId, channel))?.outcome
  }

  // Changes to the connection status or to any subscription outcome (for useSyncExternalStore).
  onChange(listener: () => void): () => void {
    this.changeListeners.add(listener)
    return () => this.changeListeners.delete(listener)
  }

  // Returns the release function. Calling it twice is harmless.
  subscribe(
    instrumentId: string,
    channel: MarketChannel,
    listener: MarketEventListener,
  ): () => void {
    const key = keyOf(instrumentId, channel)
    let entry = this.entries.get(key)
    const first = entry === undefined
    if (entry === undefined) {
      entry = { instrumentId, channel, listeners: new Set() }
      this.entries.set(key, entry)
    }
    // a new Set member each time: the same function subscribed twice is two subscriptions
    const own: MarketEventListener = (event) => listener(event)
    entry.listeners.add(own)
    this.cancelIdleClose()
    if (this.socket === null) {
      if (this.reconnectTimer === null) this.connect() // else the pending reconnect resends all
    } else if (first) this.send('subscribe', [entry])

    let released = false
    return () => {
      if (released) return
      released = true
      const current = this.entries.get(key)
      if (current === undefined) return
      current.listeners.delete(own)
      if (current.listeners.size === 0) {
        this.entries.delete(key)
        this.send('unsubscribe', [current])
        if (this.isEmpty()) this.scheduleIdleClose()
        this.notify()
      }
    }
  }

  // One chart's live indicators. Returns the release function; calling it twice is harmless. A
  // chart whose instances or identity change releases and subscribes again: the server shares
  // equal calculations between clients, so that costs nothing it did not already do.
  subscribeIndicators(request: LiveIndicatorRequest, listener: IndicatorListener): () => void {
    const entry: IndicatorEntry = { request, listener }
    this.indicators.set(request.chartId, entry)
    this.cancelIdleClose()
    if (this.socket === null) {
      if (this.reconnectTimer === null) this.connect()
    } else this.sendIndicatorSubscribe(request)

    let released = false
    return () => {
      if (released) return
      released = true
      // a later subscribe of the same chart replaced this entry: it is not ours to remove
      if (this.indicators.get(request.chartId) !== entry) return
      this.indicators.delete(request.chartId)
      this.sendRaw({ type: 'indicator_unsubscribe', chart_id: request.chartId })
      if (this.isEmpty()) this.scheduleIdleClose()
    }
  }

  // Closes for good (app sign-out): nothing reconnects afterwards until `subscribe` is called.
  close(): void {
    this.clearTimers()
    const socket = this.socket
    this.socket = null
    this.state = 'idle'
    this.attempt = 0
    for (const entry of this.entries.values()) entry.outcome = undefined
    if (socket) {
      socket.onclose = null
      socket.close()
    }
    this.notify()
  }

  // -- internals ---------------------------------------------------------------------------
  private connect(): void {
    this.state = this.attempt === 0 ? 'connecting' : 'reconnecting'
    const socket = new WebSocket(this.url)
    this.socket = socket

    socket.onopen = () => {
      this.state = 'open'
      const reconnected = this.openedBefore
      this.openedBefore = true
      this.stableTimer = setTimeout(() => {
        this.attempt = 0
      }, STABLE_CONNECTION_MS)
      // the server starts every socket empty: send the whole registry
      if (this.entries.size > 0) this.send('subscribe', [...this.entries.values()])
      for (const { request } of this.indicators.values()) this.sendIndicatorSubscribe(request)
      if (reconnected) {
        for (const { listener } of [...this.indicators.values()]) {
          listener({ type: 'indicator_reconnected' })
        }
      }
      this.notify()
    }

    socket.onmessage = (message: MessageEvent<string>) => {
      let frame: unknown
      try {
        frame = JSON.parse(message.data)
      } catch {
        return // a malformed frame is ignored; the server sends only JSON
      }
      this.handle(frame)
    }

    socket.onclose = () => {
      if (this.stableTimer) clearTimeout(this.stableTimer)
      this.socket = null
      for (const entry of this.entries.values()) entry.outcome = undefined // stale until re-acked
      if (this.isEmpty()) {
        this.state = 'idle'
        this.notify()
        return
      }
      this.state = 'reconnecting'
      const delay = delayForAttempt(this.attempt)
      this.attempt += 1
      this.reconnectTimer = setTimeout(() => {
        this.reconnectTimer = null
        this.connect()
      }, delay)
      this.notify()
    }
  }

  private handle(frame: unknown): void {
    if (typeof frame !== 'object' || frame === null) return
    const message = frame as Record<string, unknown>
    if (message.type === 'subscription_ack') {
      this.applyAck(message as { accepted?: Accepted[]; rejected?: Rejected[] })
      return
    }
    if (message.type === 'bar' || message.type === 'quote' || message.type === 'trade') {
      const event = message as unknown as MarketEvent
      const entry = this.entries.get(keyOf(event.instrument_id, EVENT_CHANNEL[event.type]))
      if (entry) for (const listener of [...entry.listeners]) listener(event)
    }
    if (typeof message.type === 'string' && INDICATOR_TYPES.has(message.type)) {
      this.deliverIndicator(message as unknown as IndicatorMessage)
      return
    }
    // hello / heartbeat / pong / unsubscription_ack / error need no client state
  }

  private deliverIndicator(message: IndicatorMessage): void {
    const chartId = 'chart_id' in message ? message.chart_id : undefined
    if (chartId === undefined) {
      for (const { listener } of [...this.indicators.values()]) listener(message)
      return
    }
    this.indicators.get(chartId)?.listener(message)
  }

  private applyAck(ack: { accepted?: Accepted[]; rejected?: Rejected[] }): void {
    for (const item of ack.accepted ?? []) {
      for (const channel of item.channels) {
        const entry = this.entries.get(keyOf(item.instrument_id, channel as MarketChannel))
        if (entry) {
          entry.outcome = {
            status: 'accepted',
            provider_id: item.provider_id,
            feed_id: item.feed_id,
            quality: item.quality,
          }
        }
      }
    }
    for (const item of ack.rejected ?? []) {
      for (const channel of item.channels) {
        const entry = this.entries.get(keyOf(item.instrument_id, channel as MarketChannel))
        if (entry) entry.outcome = { status: 'rejected', reason: item.reason }
      }
    }
    this.notify()
  }

  private send(type: 'subscribe' | 'unsubscribe', entries: Entry[]): void {
    const socket = this.socket
    if (socket === null || socket.readyState !== OPEN || entries.length === 0) return
    this.requestCounter += 1
    const grouped = new Map<string, MarketChannel[]>()
    for (const entry of entries) {
      grouped.set(entry.instrumentId, [...(grouped.get(entry.instrumentId) ?? []), entry.channel])
    }
    socket.send(
      JSON.stringify({
        type,
        request_id: `c${this.requestCounter}`,
        subscriptions: [...grouped].map(([instrument_id, channels]) => ({
          instrument_id,
          channels,
        })),
      }),
    )
  }

  private isEmpty(): boolean {
    return this.entries.size === 0 && this.indicators.size === 0
  }

  private sendIndicatorSubscribe(request: LiveIndicatorRequest): void {
    this.sendRaw({
      type: 'indicator_subscribe',
      chart_id: request.chartId,
      instrument_id: request.instrumentId,
      timeframe: request.timeframe,
      session_policy: request.sessionPolicy,
      instances: request.instances,
    })
  }

  private sendRaw(message: Record<string, unknown>): void {
    const socket = this.socket
    if (socket === null || socket.readyState !== OPEN) return
    socket.send(JSON.stringify(message))
  }

  private scheduleIdleClose(): void {
    this.cancelIdleClose()
    this.idleTimer = setTimeout(() => {
      if (this.isEmpty()) this.close()
    }, IDLE_CLOSE_MS)
  }

  private cancelIdleClose(): void {
    if (this.idleTimer) clearTimeout(this.idleTimer)
    this.idleTimer = null
  }

  private clearTimers(): void {
    for (const timer of [this.stableTimer, this.reconnectTimer, this.idleTimer]) {
      if (timer) clearTimeout(timer)
    }
    this.stableTimer = this.reconnectTimer = this.idleTimer = null
  }

  private notify(): void {
    for (const listener of this.changeListeners) listener()
  }
}
