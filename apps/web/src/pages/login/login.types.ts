// M2.12 login form states.
export type LoginFormStatus =
  | 'IDLE'
  | 'SUBMITTING'
  | 'INVALID_CREDENTIALS'
  | 'RATE_LIMITED'
  | 'SERVICE_UNAVAILABLE'
  | 'SESSION_CREATED'

// M2.12's exact user-facing messages. An outage must never read as a
// rejection of the credentials, and neither message reveals which field was
// wrong.
export const LOGIN_MESSAGES = {
  INVALID_CREDENTIALS: 'The username or password is incorrect.',
  RATE_LIMITED: 'Too many sign-in attempts. Try again later.',
  SERVICE_UNAVAILABLE:
    'Sign-in service is temporarily unavailable. Your credentials were not rejected. Try again.',
} as const
