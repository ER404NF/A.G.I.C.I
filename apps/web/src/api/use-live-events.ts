import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { acquireSystemSocket } from './shared-system-socket'

// M9.27: the server pushes `market_event.created` over the one system socket. The message names the
// event and carries no text, so the page refetches what it shows instead of patching it: every list
// of events (the feed, an instrument's panel, the chart's markers) and the headlines (a headline
// shows the type of the event it became). Nothing is shown from the message itself.
//
// Refetching is also the repair for what a push cannot promise: `system.resync` (this socket fell
// behind) and a `system.hello` after the first one (the connection dropped and came back, so events
// may have been missed in between) both refetch. Pages keep polling every minute besides, so a push
// that never arrives costs a minute, not correctness.
const REFETCH_ROOTS = [['events'], ['news']] as const

export function useLiveEvents(): void {
  const queryClient = useQueryClient()
  useEffect(() => {
    let hellos = 0
    const refetch = () => {
      for (const queryKey of REFETCH_ROOTS) void queryClient.invalidateQueries({ queryKey })
    }
    return acquireSystemSocket((envelope) => {
      if (envelope.type === 'market_event.created' || envelope.type === 'system.resync') {
        refetch()
      } else if (envelope.type === 'system.hello') {
        hellos += 1
        if (hellos > 1) refetch()
      }
    })
  }, [queryClient])
}
