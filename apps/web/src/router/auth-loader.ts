import type { QueryClient } from '@tanstack/react-query'
import { redirect } from 'react-router'
import { PRIVATE_QUERY_ROOTS } from '../api/query-keys'
import { closeMarketSocket } from '../api/use-market-socket'
import { setActiveAiConversation } from '../features/ai/active-conversation'
import { setActiveRun } from '../features/ai/active-run'
import { sessionQueryOptions } from '../hooks/use-session'
import { fetchFirstRun } from '../services/first-run.service'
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

// A sign-in page nobody can use yet would be a dead end: the installed app has no owner until the
// first start is finished. A check that fails changes nothing.
async function ownerIsMissing(): Promise<boolean> {
  const firstRun = await fetchFirstRun()
  return firstRun !== null && firstRun.desktop && firstRun.owner_required
}

// /login is public-only: a valid session skips it (M2.1).
export function publicOnlyLoader(queryClient: QueryClient) {
  return async () => {
    const session = await ensureSession(queryClient)
    if (session.status === 'authenticated') throw redirect(ROUTES.app)
    if (await ownerIsMissing()) throw redirect(ROUTES.setup)
    return session
  }
}

// /setup is the first run of the installed app. A signed-in visitor has nothing to do there, and once
// the owner exists the page only leads to the sign-in. When the check itself fails the page still
// opens and says so: it never sends a new user to a sign-in they cannot have.
export function firstRunLoader(queryClient: QueryClient) {
  return async () => {
    // a password reset opens for everybody: its one-time link is what allows it, not the session
    if (window.location.hash.startsWith('#reset=')) return { available: true }
    const session = await ensureSession(queryClient)
    if (session.status === 'authenticated') throw redirect(ROUTES.app)
    const firstRun = await fetchFirstRun()
    if (firstRun !== null && !(firstRun.desktop && firstRun.owner_required)) {
      throw redirect(ROUTES.login)
    }
    return { available: firstRun !== null }
  }
}

// `/` is an auth-aware redirect (M2.6).
export function rootLoader(queryClient: QueryClient) {
  return async () => {
    const session = await ensureSession(queryClient)
    if (session.status === 'authenticated') throw redirect(ROUTES.app)
    throw redirect(
      session.status === 'unauthenticated' && (await ownerIsMissing())
        ? ROUTES.setup
        : ROUTES.login,
    )
  }
}
