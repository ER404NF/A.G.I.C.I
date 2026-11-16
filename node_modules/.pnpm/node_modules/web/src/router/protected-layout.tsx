import type { JSX } from 'react'
import { Navigate, useLocation } from 'react-router'
import { AppShell } from '../components/app-shell/app-shell'
import { Button } from '../components/ui/button'
import { ErrorState } from '../components/ui/error-state'
import { Spinner } from '../components/ui/spinner'
import { useSession } from '../hooks/use-session'
import { loginPathFor } from './routes'

// M2.7 / M2.8: the protected layout route. It renders the route ONLY for an
// authenticated session (fail closed):
//   authenticated   -> the app
//   unauthenticated -> /login (e.g. a confirmed 401 or sign-out cleared it)
//   unavailable     -> a retryable "unavailable" state; never "wrong password"
//   checking        -> a neutral placeholder, never protected content
export function ProtectedLayout(): JSX.Element {
  const session = useSession()
  const location = useLocation()

  if (session.status === 'unauthenticated') {
    return (
      <Navigate
        to={loginPathFor(`${location.pathname}${location.search}${location.hash}`)}
        replace
      />
    )
  }

  if (session.status === 'unavailable') {
    return (
      <main className="flex min-h-full items-center justify-center bg-tp-app p-6">
        <ErrorState
          title="Cannot verify your session"
          description="The service is temporarily unavailable. Your session was not ended. Try again."
          action={
            <Button variant="primary" onClick={() => void session.refetch()}>
              Try again
            </Button>
          }
        />
      </main>
    )
  }

  if (session.status === 'checking') {
    return (
      <main
        aria-busy="true"
        className="flex min-h-full items-center justify-center gap-2 bg-tp-app text-tp-muted"
      >
        <Spinner /> Checking your session…
      </main>
    )
  }

  // Only an authenticated session ever reaches the shell (and its outlet).
  return <AppShell />
}
