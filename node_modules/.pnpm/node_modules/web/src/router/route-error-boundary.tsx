import type { JSX } from 'react'
import { isRouteErrorResponse, Link, useRouteError } from 'react-router'
import { ErrorState } from '../components/ui/error-state'
import { ROUTES } from './routes'

// M2.7: every major route group has an error element. Production output never
// includes a stack or the raw error message (M1.17's rule, applied to the UI).
export function RouteErrorBoundary(): JSX.Element {
  const error = useRouteError()
  const notFound = isRouteErrorResponse(error) && error.status === 404

  if (import.meta.env.DEV && !notFound) {
    console.error(error)
  }

  return (
    <main className="flex min-h-full items-center justify-center bg-tp-app p-6">
      <ErrorState
        title={notFound ? 'Page not found' : 'Something went wrong'}
        description={
          notFound
            ? 'That page does not exist.'
            : 'An unexpected error occurred. Try again, or go back to the workspace.'
        }
        action={
          <Link
            to={ROUTES.app}
            className="tp-target inline-flex items-center rounded-tp-md bg-tp-accent px-4 font-semibold text-tp-on-accent"
          >
            Go to workspace
          </Link>
        }
      />
    </main>
  )
}
