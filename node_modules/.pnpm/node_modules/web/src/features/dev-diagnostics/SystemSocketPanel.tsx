import type { JSX } from 'react'
import { useSystemSocket } from '../../api/use-system-socket'

// Development-only proof that the authenticated `WS /api/v1/ws/system`
// channel works (M1.14; M1.53 gate "system WebSocket hello works").
export function SystemSocketPanel(): JSX.Element {
  const { hello, lastMessage } = useSystemSocket()

  return (
    <section aria-labelledby="system-socket-heading">
      <h2 id="system-socket-heading">System WebSocket</h2>
      {hello ? (
        <p data-testid="ws-hello">
          Connected — protocol v{hello.version}, connection {String(hello.payload.connection_id)}
        </p>
      ) : (
        <p data-testid="ws-hello">Connecting…</p>
      )}
      {lastMessage && lastMessage.type !== 'system.hello' && (
        <p data-testid="ws-last">Last message: {lastMessage.type}</p>
      )}
    </section>
  )
}
