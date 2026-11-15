import type { QueryClient } from '@tanstack/react-query'
import { api } from '../api/client'
import { queryKeys } from '../api/query-keys'

// M2.8 session contract. M1 owns the real mechanics (opaque HttpOnly cookie);
// M2 only consumes them through `GET /auth/me`, `POST /auth/login` and
// `POST /auth/logout`. Nothing here can read the cookie.
export interface SessionUser {
  id: string
  email: string
  isOwner: boolean
}

export type SessionState =
  | { status: 'checking' }
  | { status: 'authenticated'; user: SessionUser }
  | { status: 'unauthenticated' }
  | { status: 'unavailable'; retryable: boolean }

export type ResolvedSessionState = Exclude<SessionState, { status: 'checking' }>

interface ApiUser {
  id: string
  email: string
  is_owner: boolean
}

function toSessionUser(user: ApiUser): SessionUser {
  return { id: user.id, email: user.email, isOwner: user.is_owner }
}

// A transient failure (network drop, 5xx) is NOT "signed out": it is
// `unavailable`, so protected routes fail closed without pretending the
// credentials were wrong (M2.1 reliability gates, M2.127).
export async function fetchSession(): Promise<ResolvedSessionState> {
  try {
    const { data, response } = await api.GET('/api/v1/auth/me')
    if (response.status === 200 && data) {
      return { status: 'authenticated', user: toSessionUser(data) }
    }
    if (response.status === 401 || response.status === 403) {
      return { status: 'unauthenticated' }
    }
    return { status: 'unavailable', retryable: true }
  } catch {
    return { status: 'unavailable', retryable: true }
  }
}

// M2.12: exactly these outcomes, so the form can show the right message and
// an outage never reads as "wrong password".
export type LoginResult =
  | { kind: 'ok'; user: SessionUser }
  | { kind: 'invalid_credentials' }
  | { kind: 'rate_limited' }
  | { kind: 'service_unavailable' }

// M2.101: the credentials are sent exactly as typed. The backend owns
// normalization (it trims and lowercases the e-mail); the password is never
// trimmed or rewritten.
export async function login(username: string, password: string): Promise<LoginResult> {
  try {
    const { data, response } = await api.POST('/api/v1/auth/login', {
      body: { email: username, password },
    })
    if (response.status === 200 && data) return { kind: 'ok', user: toSessionUser(data.user) }
    if (response.status === 401) return { kind: 'invalid_credentials' }
    if (response.status === 429) return { kind: 'rate_limited' }
    // A 422 means the value could not be a valid identifier at all; that is
    // still "not accepted", not an outage.
    if (response.status === 422) return { kind: 'invalid_credentials' }
    return { kind: 'service_unavailable' }
  } catch {
    return { kind: 'service_unavailable' }
  }
}

export async function logout(): Promise<boolean> {
  try {
    const { response } = await api.POST('/api/v1/auth/logout')
    // 401 = the session was already gone: the goal (signed out) is met.
    return response.ok || response.status === 401
  } catch {
    return false
  }
}

// One typed way to write the cached session (login success, sign-out, a
// confirmed 401). Typed through a local variable so the discriminated union
// is not widened by TanStack's `Updater` overloads.
export function setSessionState(queryClient: QueryClient, state: SessionState): void {
  queryClient.setQueryData(queryKeys.session, state)
}
