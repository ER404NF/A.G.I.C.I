import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MarketSocket, marketSocketUrl, type MarketEvent } from './market-socket'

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

  // test-only: the server side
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
const BTC = '00000000-0000-0000-0000-000000000077'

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

function subscribeFrames(socket: MockWebSocket): Record<string, unknown>[] {
  return socket.sent.filter((frame) => frame.type === 'subscribe')
}

function last(): MockWebSocket {
  const socket = MockWebSocket.instances.at(-1)
  if (!socket) throw new Error('no socket was created')
  return socket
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

describe('marketSocketUrl', () => {
  it('turns the page origin into the market-data socket URL', () => {
    expect(marketSocketUrl('https://app.example')).toBe('wss://app.example/api/v1/ws/market-data')
    expect(marketSocketUrl('http://localhost:5173')).toBe(
      'ws://localhost:5173/api/v1/ws/market-data',
    )
  })
})

describe('MarketSocket', () => {
  it('does not connect until something subscribes', () => {
    const socket = new MarketSocket('ws://x/api/v1/ws/market-data')
    expect(MockWebSocket.instances).toHaveLength(0)
    expect(socket.status).toBe('idle')
  })

  it('shares ONE underlying subscription between components (reference count)', () => {
    const socket = new MarketSocket('ws://x')
    const chart = vi.fn()
    const watchlist = vi.fn()
    const releaseChart = socket.subscribe(AAPL, 'quote', chart)
    last().open()
    const releaseWatchlist = socket.subscribe(AAPL, 'quote', watchlist)

    expect(MockWebSocket.instances).toHaveLength(1) // one socket for the whole app
    expect(subscribeFrames(last())).toHaveLength(1) // the second component added nothing
    expect(socket.subscriptionCount).toBe(1)

    last().receive(quote(AAPL) as unknown as Record<string, unknown>)
    expect(chart).toHaveBeenCalledTimes(1)
    expect(watchlist).toHaveBeenCalledTimes(1)

    releaseChart()
    expect(last().sent.filter((f) => f.type === 'unsubscribe')).toHaveLength(0) // still needed
    releaseWatchlist()
    expect(last().sent.filter((f) => f.type === 'unsubscribe')).toHaveLength(1)
    expect(socket.subscriptionCount).toBe(0)
  })

  it('sends only an instrument id and channels: never a provider or a URL', () => {
    const socket = new MarketSocket('ws://x')
    socket.subscribe(AAPL, 'bar_1m', vi.fn())
    socket.subscribe(AAPL, 'quote', vi.fn())
    last().open()
    const [frame] = subscribeFrames(last())
    expect(frame).toMatchObject({
      type: 'subscribe',
      subscriptions: [{ instrument_id: AAPL, channels: ['bar_1m', 'quote'] }],
    })
    expect(JSON.stringify(frame)).not.toMatch(/provider|url|http/i)
    expect(typeof (frame as { request_id: unknown }).request_id).toBe('string')
  })

  it('routes an event only to listeners of that instrument and channel', () => {
    const socket = new MarketSocket('ws://x')
    const aaplQuote = vi.fn()
    const btcQuote = vi.fn()
    const aaplTrade = vi.fn()
    socket.subscribe(AAPL, 'quote', aaplQuote)
    socket.subscribe(BTC, 'quote', btcQuote)
    socket.subscribe(AAPL, 'trade', aaplTrade)
    last().open()
    last().receive(quote(AAPL) as unknown as Record<string, unknown>)
    expect(aaplQuote).toHaveBeenCalledTimes(1)
    expect(btcQuote).not.toHaveBeenCalled()
    expect(aaplTrade).not.toHaveBeenCalled()
  })

  it('records what the SERVER decided: the accepted source, or the reason for a rejection', () => {
    const socket = new MarketSocket('ws://x')
    socket.subscribe(AAPL, 'quote', vi.fn())
    socket.subscribe(BTC, 'quote', vi.fn())
    const changed = vi.fn()
    socket.onChange(changed)
    last().open()
    last().receive({
      type: 'subscription_ack',
      request_id: 'c1',
      accepted: [
        {
          instrument_id: AAPL,
          channels: ['quote'],
          provider_id: 'alpaca',
          feed_id: 'iex',
          quality: 'FREE_EXCHANGE_LIMITED',
        },
      ],
      rejected: [{ instrument_id: BTC, channels: ['quote'], reason: 'SOURCE_BUDGET_EXHAUSTED' }],
    })
    expect(socket.outcome(AAPL, 'quote')).toEqual({
      status: 'accepted',
      provider_id: 'alpaca',
      feed_id: 'iex',
      quality: 'FREE_EXCHANGE_LIMITED',
    })
    expect(socket.outcome(BTC, 'quote')).toEqual({
      status: 'rejected',
      reason: 'SOURCE_BUDGET_EXHAUSTED',
    })
    expect(changed).toHaveBeenCalled()
  })

  it('resubscribes everything after a reconnect, because the server forgets', () => {
    const socket = new MarketSocket('ws://x')
    socket.subscribe(AAPL, 'quote', vi.fn())
    socket.subscribe(BTC, 'trade', vi.fn())
    last().open()
    last().receive({
      type: 'subscription_ack',
      request_id: 'c1',
      accepted: [
        {
          instrument_id: AAPL,
          channels: ['quote'],
          provider_id: 'alpaca',
          feed_id: 'iex',
          quality: 'Q',
        },
      ],
      rejected: [],
    })
    last().drop()
    expect(socket.status).toBe('reconnecting')
    expect(socket.outcome(AAPL, 'quote')).toBeUndefined() // stale until re-acked

    vi.advanceTimersByTime(500) // first attempt: 500ms at maximum jitter
    expect(MockWebSocket.instances).toHaveLength(2)
    last().open()
    expect(socket.status).toBe('open')
    const [frame] = subscribeFrames(last())
    expect(frame).toMatchObject({
      subscriptions: [
        { instrument_id: AAPL, channels: ['quote'] },
        { instrument_id: BTC, channels: ['trade'] },
      ],
    })
  })

  it('backs off further when the link keeps dropping without staying up', () => {
    const socket = new MarketSocket('ws://x')
    socket.subscribe(AAPL, 'quote', vi.fn())
    last().open()
    last().drop()
    vi.advanceTimersByTime(500)
    last().open()
    last().drop() // dropped before the connection proved stable
    vi.advanceTimersByTime(999)
    expect(MockWebSocket.instances).toHaveLength(2) // second attempt waits 1s, not 0.5s
    vi.advanceTimersByTime(1)
    expect(MockWebSocket.instances).toHaveLength(3)
  })

  it('does not open a second socket while a reconnect is already pending', () => {
    const socket = new MarketSocket('ws://x')
    socket.subscribe(AAPL, 'quote', vi.fn())
    last().open()
    last().drop()
    socket.subscribe(BTC, 'quote', vi.fn()) // arrives during the backoff
    expect(MockWebSocket.instances).toHaveLength(1)
    vi.advanceTimersByTime(500)
    last().open()
    expect(subscribeFrames(last())[0]).toMatchObject({
      subscriptions: [
        { instrument_id: AAPL, channels: ['quote'] },
        { instrument_id: BTC, channels: ['quote'] },
      ],
    })
  })

  it('queues a subscription made before the socket is open and sends it on open', () => {
    const socket = new MarketSocket('ws://x')
    socket.subscribe(AAPL, 'quote', vi.fn())
    expect(last().sent).toHaveLength(0)
    last().open()
    expect(subscribeFrames(last())).toHaveLength(1)
  })

  it('keeps the socket through a short gap between two charts, then closes it when idle', () => {
    const socket = new MarketSocket('ws://x')
    const release = socket.subscribe(AAPL, 'bar_1m', vi.fn())
    last().open()
    release()
    vi.advanceTimersByTime(2000)
    const again = socket.subscribe(BTC, 'bar_1m', vi.fn()) // the next chart mounts
    expect(MockWebSocket.instances).toHaveLength(1) // same socket
    again()
    vi.advanceTimersByTime(5000)
    expect(last().closedByClient).toBe(true)
    expect(socket.status).toBe('idle')
  })

  it('a released listener never fires again, and releasing twice is harmless', () => {
    const socket = new MarketSocket('ws://x')
    const listener = vi.fn()
    const other = vi.fn()
    const release = socket.subscribe(AAPL, 'quote', listener)
    socket.subscribe(AAPL, 'quote', other)
    last().open()
    release()
    release()
    last().receive(quote(AAPL) as unknown as Record<string, unknown>)
    expect(listener).not.toHaveBeenCalled()
    expect(other).toHaveBeenCalledTimes(1)
    expect(socket.subscriptionCount).toBe(1)
  })

  it('close() drops the connection for good and forgets outcomes (sign-out)', () => {
    const socket = new MarketSocket('ws://x')
    socket.subscribe(AAPL, 'quote', vi.fn())
    last().open()
    socket.close()
    expect(last().closedByClient).toBe(true)
    vi.advanceTimersByTime(60000)
    expect(MockWebSocket.instances).toHaveLength(1) // nothing reconnected
    expect(socket.status).toBe('idle')
  })

  it('ignores malformed frames and frames it has no use for', () => {
    const socket = new MarketSocket('ws://x')
    const listener = vi.fn()
    socket.subscribe(AAPL, 'quote', listener)
    last().open()
    last().onmessage?.({ data: '{not json' } as MessageEvent<string>)
    last().receive({ type: 'hello', version: 1 })
    last().receive({ type: 'heartbeat', server_time_ns: '1' })
    last().receive({ type: 'error', code: 'BAD_REQUEST', message: 'x' })
    expect(listener).not.toHaveBeenCalled()
  })
})
