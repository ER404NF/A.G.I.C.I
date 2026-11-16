import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  MarketSocket,
  type IndicatorMessage,
  type LiveIndicatorRequest,
  type MarketEvent,
} from './market-socket'

// Live indicators (M6.130-M6.133): the same socket, one subscription per chart.
class MockWebSocket {
  static instances: MockWebSocket[] = []

  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onmessage: ((event: MessageEvent<string>) => void) | null = null
  readyState = 0
  readonly sent: Record<string, unknown>[] = []
  closedByClient = false
  readonly url: string

  constructor(url: string) {
    this.url = url
    MockWebSocket.instances.push(this)
  }

  send(data: string): void {
    this.sent.push(JSON.parse(data) as Record<string, unknown>)
  }

  close(): void {
    this.closedByClient = true
    this.readyState = 3
    this.onclose?.()
  }

  open(): void {
    this.readyState = 1
    this.onopen?.()
  }

  receive(frame: Record<string, unknown>): void {
    this.onmessage?.({ data: JSON.stringify(frame) } as MessageEvent<string>)
  }

  drop(): void {
    this.readyState = 3
    this.onclose?.()
  }
}

const AAPL = '00000000-0000-0000-0000-000000000001'

function quote(instrumentId: string): MarketEvent {
  return {
    type: 'quote',
    instrument_id: instrumentId,
    provider_id: 'alpaca',
    feed_id: 'iex',
    quality: 'FREE_EXCHANGE_LIMITED',
    event_time_ns: '1700000040123456789',
    payload: { bid_price: '187.25', ask_price: '187.30' },
  }
}

function last(): MockWebSocket {
  const socket = MockWebSocket.instances.at(-1)
  if (!socket) throw new Error('no socket was created')
  return socket
}

const CHART: LiveIndicatorRequest = {
  chartId: 'chart-a',
  instrumentId: AAPL,
  timeframe: '1m',
  sessionPolicy: 'REGULAR_ONLY',
  instances: [{ instance_id: 'e1', indicator_id: 'ema', parameters: { length: 20 } }],
}

function frames(socket: MockWebSocket, type: string): Record<string, unknown>[] {
  return socket.sent.filter((frame) => frame.type === type)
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

describe('MarketSocket live indicators', () => {
  it('subscribes on the market-data socket itself, never on a second one', () => {
    const socket = new MarketSocket('ws://x')
    socket.subscribe(AAPL, 'bar_1m', vi.fn())
    socket.subscribeIndicators(CHART, vi.fn())
    last().open()
    expect(MockWebSocket.instances).toHaveLength(1)
    expect(frames(last(), 'indicator_subscribe')).toEqual([
      {
        type: 'indicator_subscribe',
        chart_id: 'chart-a',
        instrument_id: AAPL,
        timeframe: '1m',
        session_policy: 'REGULAR_ONLY',
        instances: CHART.instances,
      },
    ])
  })

  it('opens the socket for an indicator-only chart and sends once it is open, then at once', () => {
    const socket = new MarketSocket('ws://x')
    socket.subscribeIndicators(CHART, vi.fn())
    expect(MockWebSocket.instances).toHaveLength(1)
    expect(frames(last(), 'indicator_subscribe')).toHaveLength(0) // not open yet
    last().open()
    expect(frames(last(), 'indicator_subscribe')).toHaveLength(1)
    socket.subscribeIndicators({ ...CHART, chartId: 'chart-b' }, vi.fn())
    expect(frames(last(), 'indicator_subscribe')).toHaveLength(2)
  })

  it('delivers each message to the chart it names, and a chartless one to every chart', () => {
    const socket = new MarketSocket('ws://x')
    const a = vi.fn()
    const b = vi.fn()
    socket.subscribeIndicators(CHART, a)
    socket.subscribeIndicators({ ...CHART, chartId: 'chart-b' }, b)
    last().open()
    const update = {
      type: 'indicator_update',
      chart_id: 'chart-b',
      instance_id: 'e1',
      indicator_id: 'ema',
      time_ns: '1',
      calculation_revision: 1,
      bar_revision: 0,
      values: { value: 1.5 },
      warmup: false,
      state: 'FINAL',
    }
    last().receive(update)
    expect(a).not.toHaveBeenCalled()
    expect(b).toHaveBeenCalledWith(update)
    last().receive({ type: 'indicator_resync', reason: 'OUTBOX_OVERFLOW' })
    expect(a).toHaveBeenCalledTimes(1)
    expect(b).toHaveBeenCalledTimes(2)
    last().receive({ ...update, chart_id: 'nobody' }) // a chart that left: nothing to do
    expect(a).toHaveBeenCalledTimes(1)
    expect(b).toHaveBeenCalledTimes(2)
  })

  it('keeps indicator messages and market events apart', () => {
    const socket = new MarketSocket('ws://x')
    const market = vi.fn()
    const indicators = vi.fn()
    socket.subscribe(AAPL, 'quote', market)
    socket.subscribeIndicators(CHART, indicators)
    last().open()
    last().receive({ type: 'indicator_invalidate', chart_id: 'chart-a', instance_id: 'e1' })
    last().receive({ ...quote(AAPL) })
    expect(market).toHaveBeenCalledTimes(1)
    expect(indicators).toHaveBeenCalledTimes(1)
  })

  it('subscribes every chart again after a reconnect and tells them the socket was away', () => {
    const socket = new MarketSocket('ws://x')
    const messages: IndicatorMessage[] = []
    socket.subscribeIndicators(CHART, (m) => messages.push(m))
    last().open()
    expect(messages).toEqual([]) // the first open is not a reconnect
    last().drop()
    vi.advanceTimersByTime(500)
    last().open()
    expect(frames(last(), 'indicator_subscribe')).toHaveLength(1) // the server forgot
    expect(messages).toEqual([{ type: 'indicator_reconnected' }])
  })

  it('release unsubscribes the chart; releasing twice or after a replacement is harmless', () => {
    const socket = new MarketSocket('ws://x')
    const release = socket.subscribeIndicators(CHART, vi.fn())
    last().open()
    release()
    release()
    expect(frames(last(), 'indicator_unsubscribe')).toEqual([
      { type: 'indicator_unsubscribe', chart_id: 'chart-a' },
    ])
    // a chart that subscribes again (its instances changed) replaces its entry; the old release
    // must not tear down the new subscription
    const old = socket.subscribeIndicators(CHART, vi.fn())
    const fresh = socket.subscribeIndicators({ ...CHART, instances: [] }, vi.fn())
    old()
    expect(frames(last(), 'indicator_unsubscribe')).toHaveLength(1)
    fresh()
    expect(frames(last(), 'indicator_unsubscribe')).toHaveLength(2)
  })

  it('an unsubscribed chart receives nothing more, and an idle socket closes', () => {
    const socket = new MarketSocket('ws://x')
    const listener = vi.fn()
    const release = socket.subscribeIndicators(CHART, listener)
    last().open()
    release()
    last().receive({ type: 'indicator_invalidate', chart_id: 'chart-a', instance_id: 'e1' })
    expect(listener).not.toHaveBeenCalled()
    vi.advanceTimersByTime(5000)
    expect(last().closedByClient).toBe(true)
  })

  it('a market subscription alongside keeps the socket open when the indicators leave', () => {
    const socket = new MarketSocket('ws://x')
    socket.subscribe(AAPL, 'quote', vi.fn())
    const release = socket.subscribeIndicators(CHART, vi.fn())
    last().open()
    release()
    vi.advanceTimersByTime(5000)
    expect(last().closedByClient).toBe(false)
  })

  it('a chart with only indicators keeps the socket while market subscriptions come and go', () => {
    const socket = new MarketSocket('ws://x')
    const releaseMarket = socket.subscribe(AAPL, 'quote', vi.fn())
    socket.subscribeIndicators(CHART, vi.fn())
    last().open()
    releaseMarket()
    vi.advanceTimersByTime(10_000)
    expect(last().closedByClient).toBe(false)
  })

  it('reconnects for a chart with only indicators when the link drops', () => {
    const socket = new MarketSocket('ws://x')
    socket.subscribeIndicators(CHART, vi.fn())
    last().open()
    last().drop()
    expect(socket.status).toBe('reconnecting')
    vi.advanceTimersByTime(500)
    expect(MockWebSocket.instances).toHaveLength(2)
  })
})
