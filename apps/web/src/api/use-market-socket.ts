import { useEffect, useRef, useSyncExternalStore } from 'react'
import {
  MarketSocket,
  marketSocketUrl,
  type MarketChannel,
  type MarketEventListener,
  type SubscriptionOutcome,
} from './market-socket'

// The single app-wide market-data socket (M4.130). Created lazily on first use; nothing connects
// until a component subscribes.
let shared: MarketSocket | null = null

export function getMarketSocket(): MarketSocket {
  shared ??= new MarketSocket(marketSocketUrl(window.location.origin))
  return shared
}

// Sign-out / confirmed 401: drop the connection and every subscription (M2.8, M2.110).
export function closeMarketSocket(): void {
  shared?.close()
  shared = null
}

// Subscribes while the component is mounted. The handler may change between renders without
// resubscribing: only (instrumentId, channel) decide the subscription. `instrumentId = null`
// means "nothing to show yet".
export function useMarketSubscription(
  instrumentId: string | null,
  channel: MarketChannel,
  onEvent: MarketEventListener,
): void {
  const handler = useRef(onEvent)
  useEffect(() => {
    handler.current = onEvent
  })
  useEffect(() => {
    if (instrumentId === null) return
    return getMarketSocket().subscribe(instrumentId, channel, (event) => handler.current(event))
  }, [instrumentId, channel])
}

const NO_OUTCOME = { outcome: undefined, status: 'idle' } as const

interface MarketSubscriptionState {
  // What the SERVER decided (source + quality, or why it refused). Undefined until acked.
  outcome: SubscriptionOutcome | undefined
  status: 'idle' | 'connecting' | 'open' | 'reconnecting'
}

// Server-decided source/quality and the connection status for one subscription, for labels like
// "LIVE · IEX" and for showing why a symbol is not streaming (e.g. SOURCE_BUDGET_EXHAUSTED).
export function useMarketSubscriptionState(
  instrumentId: string | null,
  channel: MarketChannel,
): MarketSubscriptionState {
  const socket = getMarketSocket()
  const outcome = useSyncExternalStore(
    (notify) => socket.onChange(notify),
    () => (instrumentId === null ? undefined : socket.outcome(instrumentId, channel)),
  )
  const status = useSyncExternalStore(
    (notify) => socket.onChange(notify),
    () => socket.status,
  )
  return instrumentId === null ? NO_OUTCOME : { outcome, status }
}
