import type { Middleware } from 'openapi-fetch'

// M2.8 / M2.110: when a PROTECTED request comes back 401 the session is gone
// (expired, revoked elsewhere). The app registers one handler that drops the
// cached session and private data and sends the user to /login; this
// middleware only detects the condition.
//
// `/auth/me` and `/auth/login` legitimately answer 401 ("not signed in" /
// "wrong credentials") and are handled by their own callers, so they never
// trigger it.
type UnauthorizedHandler = () => void

let handler: UnauthorizedHandler | null = null

export function setUnauthorizedHandler(next: UnauthorizedHandler | null): void {
  handler = next
}

const EXEMPT_PATHS = ['/api/v1/auth/me', '/api/v1/auth/login']

export function isExemptFromUnauthorizedHandling(url: string): boolean {
  try {
    const { pathname } = new URL(url, window.location.origin)
    return EXEMPT_PATHS.includes(pathname)
  } catch {
    return true
  }
}

export const unauthorizedMiddleware: Middleware = {
  onResponse({ response }) {
    if (response.status === 401 && !isExemptFromUnauthorizedHandling(response.url)) {
      handler?.()
    }
    return undefined
  },
}
