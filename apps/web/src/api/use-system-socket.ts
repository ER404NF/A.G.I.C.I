import { useEffect, useState } from 'react'
import { acquireSystemSocket } from './shared-system-socket'
import type { WSEnvelope } from './websocket'

export { systemSocketUrl } from './shared-system-socket'

export interface SystemSocketState {
  // The first message of a connection is `system.hello`; it carries the
  // protocol `version` (M1.14).
  hello: WSEnvelope | null
  lastMessage: WSEnvelope | null
}

// Listens to the tab's one `SystemSocket` for the lifetime of the component (M1.14: the client
// owns reconnect behaviour) and exposes the latest envelopes. The connection itself is shared
// (`shared-system-socket.ts`): this hook neither opens nor closes it unless it is the only listener.
export function useSystemSocket(): SystemSocketState {
  const [state, setState] = useState<SystemSocketState>({
    hello: null,
    lastMessage: null,
  })

  useEffect(
    () =>
      acquireSystemSocket((envelope) => {
        setState((previous) => ({
          hello: envelope.type === 'system.hello' ? envelope : previous.hello,
          lastMessage: envelope,
        }))
      }),
    [],
  )

  return state
}
