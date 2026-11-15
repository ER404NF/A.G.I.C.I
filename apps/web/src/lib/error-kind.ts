// M2.58 error-state taxonomy. A raw HTTP status is never the only explanation:
// every kind has a plain-language title and description, and the request ID
// (if the backend sent a safe one) may be offered as a technical detail —
// never a stack trace or a secret.
export type ErrorKind =
  | 'AUTHENTICATION_REQUIRED'
  | 'NETWORK_UNAVAILABLE'
  | 'SERVICE_UNAVAILABLE'
  | 'NOT_FOUND'
  | 'PERMISSION_DENIED'
  | 'NOT_IMPLEMENTED'
  | 'UNKNOWN'

export function classifyHttpStatus(status: number | null): ErrorKind {
  if (status === null) return 'NETWORK_UNAVAILABLE'
  if (status === 401) return 'AUTHENTICATION_REQUIRED'
  if (status === 403) return 'PERMISSION_DENIED'
  if (status === 404) return 'NOT_FOUND'
  if (status === 501) return 'NOT_IMPLEMENTED'
  if (status === 502 || status === 503 || status === 504) return 'SERVICE_UNAVAILABLE'
  return 'UNKNOWN'
}

export const ERROR_COPY: Record<ErrorKind, { title: string; description: string }> = {
  AUTHENTICATION_REQUIRED: {
    title: 'Sign in required',
    description: 'Your session has expired. Sign in again.',
  },
  NETWORK_UNAVAILABLE: {
    title: 'Cannot reach the service',
    description: 'Check your connection and try again. Nothing was changed.',
  },
  SERVICE_UNAVAILABLE: {
    title: 'Service temporarily unavailable',
    description: 'The service is not responding right now. Try again in a moment.',
  },
  NOT_FOUND: {
    title: 'Not found',
    description: 'What you asked for does not exist or is no longer available.',
  },
  PERMISSION_DENIED: {
    title: 'Not permitted',
    description: 'This account is not allowed to do that.',
  },
  NOT_IMPLEMENTED: {
    title: 'Not available yet',
    description: 'This capability arrives in a later milestone.',
  },
  UNKNOWN: {
    title: 'Something went wrong',
    description: 'An unexpected error occurred. Try again.',
  },
}
