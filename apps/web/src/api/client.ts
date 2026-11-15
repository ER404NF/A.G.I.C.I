import createClient, { type Middleware } from 'openapi-fetch'
import type { paths } from './schema'
import { unauthorizedMiddleware } from './unauthorized'

// M1.13: exactly one configured HTTP client instance, cookie
// credentials included so the opaque session cookie (M1.8.5) is sent
// automatically.
//
// `baseUrl` is `window.location.origin`, not `/api/v1` (M1.13's own
// illustrative example shows `/api/v1`, written assuming callers pass
// paths *relative* to it). The real, generated `schema.d.ts` — from
// FastAPI's actual OpenAPI output, not the spec's simplified example —
// keys every path as the full absolute route (`/api/v1/system/info`,
// `/health/live`, with no assumed common prefix, since health routes
// intentionally have none — M1.5.4). `baseUrl: '/api/v1'` silently
// doubled the prefix on every call (`/api/v1/api/v1/system/info`, a
// real 404) — found by actually loading the running app in a browser
// and checking the network tab, not by reading the code. `baseUrl: ''`
// looked like the fix but throws `TypeError: Invalid URL` inside
// openapi-fetch's own request construction — found immediately by
// actually running a test against it, even though (unexplained,
// browser-implementation-specific) it happened to still work when
// loaded in a real browser tab. `window.location.origin` is the one
// value that's always a valid absolute URL in every environment this
// runs in (real browser, dev server, jsdom test), so it's used
// explicitly rather than relying on empty-string fallback behavior
// that isn't consistent.
export const api = createClient<paths>({
  baseUrl: window.location.origin,
  credentials: 'include',
})

const STATE_CHANGING_METHODS = new Set(['post', 'put', 'patch', 'delete'])

function readCsrfCookie(): string | null {
  // M1.8.7: the CSRF cookie is a non-secret, JS-readable value (unlike
  // the HttpOnly session cookie) — the double-submit token itself.
  const match = document.cookie.match(/(?:^|;\s*)trading_csrf=([^;]+)/)
  const value = match?.[1]
  return value ? decodeURIComponent(value) : null
}

function newRequestId(): string {
  return crypto.randomUUID()
}

// M1.13's required request middleware:
// - add X-Request-ID if the frontend creates one, otherwise accept
//   server-generated ID (the backend always sets one — M1.18 — so
//   this is a client-generated fallback, not a requirement);
// - add X-CSRF-Token for state-changing methods;
// - never read the session cookie (HttpOnly — JavaScript cannot
//   anyway; nothing here attempts to).
export const requestContextMiddleware: Middleware = {
  onRequest({ request }) {
    if (!request.headers.has('X-Request-ID')) {
      request.headers.set('X-Request-ID', newRequestId())
    }
    if (STATE_CHANGING_METHODS.has(request.method.toLowerCase())) {
      const csrfToken = readCsrfCookie()
      if (csrfToken) {
        request.headers.set('X-CSRF-Token', csrfToken)
      }
    }
    return request
  },
}

api.use(requestContextMiddleware)
api.use(unauthorizedMiddleware)

// M1.17: normalize the standard error envelope into one frontend error
// type, so callers never need to know FastAPI's response shape.
export interface ApiErrorShape {
  code: string
  message: string
  requestId: string | null
  details: unknown
}

// Thrown for a non-2xx API response so callers get a real `Error` (with
// the normalized M1.17 envelope attached) rather than a bare object.
export class ApiRequestError extends Error {
  readonly shape: ApiErrorShape

  constructor(shape: ApiErrorShape) {
    super(shape.message)
    this.name = 'ApiRequestError'
    this.shape = shape
  }
}

export function normalizeApiError(error: unknown): ApiErrorShape {
  if (
    error &&
    typeof error === 'object' &&
    'error' in error &&
    error.error &&
    typeof error.error === 'object'
  ) {
    const inner = error.error as Record<string, unknown>
    return {
      code: typeof inner.code === 'string' ? inner.code : 'UNKNOWN',
      message: typeof inner.message === 'string' ? inner.message : 'An unexpected error occurred.',
      requestId: typeof inner.request_id === 'string' ? inner.request_id : null,
      details: inner.details ?? null,
    }
  }
  return {
    code: 'UNKNOWN',
    message: 'An unexpected error occurred.',
    requestId: null,
    details: null,
  }
}
