import type { QueryClient } from '@tanstack/react-query'
import { redirect } from 'react-router'
import { PRIVATE_QUERY_ROOTS } from '../api/query-keys'
import { closeMarketSocket } from '../api/use-market-socket'
import { setActiveAiConversation } from '../features/ai/active-conversation'
import { setActiveRun } from '../features/ai/active-run'
import { sessionQueryOptions } from '../hooks/use-session'
import type { ResolvedSessionState } from '../services/session.service'
import { loginPathFor, ROUTES } from './routes'

// Route loaders read the session through TanStack Query (one cache, one
// source of truth), then decide — they never render anything themselves.
export function ensureSession(queryClient: QueryClient): Promise<ResolvedSessionState> {
  return queryClient.fetchQuery(sessionQueryOptions())
}

// Drops every piece of private in-memory data (M2.8 step 2, M2.110): called on
// sign-out and on a confirmed 401 so nothing protected outlives the session.
export function clearPrivateData(queryClient: QueryClient): void {
  for (const root of PRIVATE_QUERY_ROOTS) {
    queryClient.removeQueries({ queryKey: [root] })
  }
  closeMarketSocket() // live subscriptions are private too (M4.130)
  setActiveAiConversation(null) // so is the conversation the assistant panel was showing (M10.125)
  setActiveRun(null) // and the run it was waiting for
}

// Protected routes fail CLOSED: only `authenticated` renders the route.
//   unauthenticated -> /login (keeping a safe return path)
//   unavailable     -> the layout shows a retryable "unavailable" state
export function protectedLoader(queryClient: QueryClient) {
  return async ({ request }: { request: Request }) => {
    const session = await ensureSession(queryClient)
    if (session.status === 'unauthenticated') {
      const url = new URL(request.url)
      throw redirect(loginPathFor(`${url.pathname}${url.search}${url.hash}`))
    }
    return session
  }
}

// /login is public-only: a valid session skips it (M2.1).
export function publicOnlyLoader(queryClient: QueryClient) {
  return async () => {
    const session = await ensureSession(queryClient)
    if (session.status === 'authenticated') throw redirect(ROUTES.app)
    return session
  }
}

// `/` is an auth-aware redirect (M2.6).
export function rootLoader(queryClient: QueryClient) {
  return async () => {
    const session = await ensureSession(queryClient)
    throw redirect(session.status === 'authenticated' ? ROUTES.app : ROUTES.login)
  }
}
