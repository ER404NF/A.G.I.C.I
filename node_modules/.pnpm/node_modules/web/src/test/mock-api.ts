import { fetchMock } from './setup'

// URL-aware fetch mock for component/router tests. Each entry maps
// "METHOD /path" to a response (or a function producing one, or `'network'`
// to simulate a dropped connection). Unmatched requests fail the test loudly
// rather than silently returning undefined.
export type MockResponder =
  | { status: number; body?: unknown }
  | 'network'
  | ((request: Request) => { status: number; body?: unknown } | 'network')

export interface ApiCall {
  method: string
  path: string
  request: Request
}

export function json(status: number, body?: unknown): Response {
  return new Response(body === undefined || status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

export const USER = { id: 'u1', email: 'owner@example.com', is_owner: true }

export function mockApi(routes: Record<string, MockResponder>): ApiCall[] {
  const calls: ApiCall[] = []
  fetchMock.mockImplementation((input: Request | string) => {
    const request = typeof input === 'string' ? new Request(input) : input
    const path = new URL(request.url).pathname
    const key = `${request.method} ${path}`
    calls.push({ method: request.method, path, request })
    const responder = routes[key]
    if (!responder) return Promise.reject(new Error(`unmocked request: ${key}`))
    const resolved = typeof responder === 'function' ? responder(request) : responder
    if (resolved === 'network') return Promise.reject(new TypeError('network down'))
    return Promise.resolve(json(resolved.status, resolved.body))
  })
  return calls
}

// A convenient "signed in" set of responses.
export const NO_WATCHLISTS: Record<string, MockResponder> = {
  'GET /api/v1/watchlists': { status: 200, body: { watchlists: [] } },
}
export const SIGNED_IN: Record<string, MockResponder> = {
  'GET /api/v1/auth/me': { status: 200, body: USER },
  ...NO_WATCHLISTS,
}
export const SIGNED_OUT: Record<string, MockResponder> = {
  'GET /api/v1/auth/me': {
    status: 401,
    body: { error: { code: 'AUTH_REQUIRED', message: 'x' } },
  },
}
