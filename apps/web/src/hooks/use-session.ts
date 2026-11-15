import { useQuery } from '@tanstack/react-query'
import { queryKeys } from '../api/query-keys'
import { fetchSession, type SessionState } from '../services/session.service'

// M1's revalidation policy: the session is security-relevant, so it is
// re-checked when the window regains focus and goes stale after 30 s. A
// failed check is `unavailable`, never silently `authenticated`.
export const SESSION_STALE_MS = 30_000

export function sessionQueryOptions() {
  return {
    queryKey: queryKeys.session,
    queryFn: fetchSession,
    staleTime: SESSION_STALE_MS,
    retry: false,
    refetchOnWindowFocus: true,
  } as const
}

export function useSession(): SessionState & {
  refetch: () => Promise<unknown>
} {
  const query = useQuery(sessionQueryOptions())
  const state: SessionState = query.data ?? { status: 'checking' }
  return { ...state, refetch: () => query.refetch() }
}
