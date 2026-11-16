import { QueryClient } from '@tanstack/react-query'
import { createAppRouter } from '../router/router'

export function createAppQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      // Capability/system metadata is slow-changing (M2.84); the session
      // query sets its own tighter policy.
      queries: {
        staleTime: 5 * 60_000,
        refetchOnWindowFocus: false,
        retry: false,
      },
    },
  })
}

// The QueryClient and the router are created ONCE, outside React state
// (M2.7, M2.50), and the router's loaders share that single client.
export function createApp() {
  const queryClient = createAppQueryClient()
  return { queryClient, router: createAppRouter(queryClient) }
}
