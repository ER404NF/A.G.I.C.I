import { QueryClientProvider, type QueryClient } from '@tanstack/react-query'
import { useEffect, type JSX } from 'react'
import { RouterProvider } from 'react-router'
import { setUnauthorizedHandler } from '../api/unauthorized'
import { clearPrivateData } from '../router/auth-loader'
import type { AppRouter } from '../router/router'
import { loginPathFor } from '../router/routes'
import { setSessionState } from '../services/session.service'
import { AppErrorBoundary } from './error-boundary'
import { ToastProvider } from '../components/ui/toast'
import { ShellProvider } from './shell/shell-context'

export interface AppBootstrapProps {
  queryClient: QueryClient
  router: AppRouter
}

// M2.50: ONE QueryClientProvider, then the router. (The shell provider joins
// between them in the next batch.)
export function AppBootstrap({ queryClient, router }: AppBootstrapProps): JSX.Element {
  useEffect(() => {
    // M2.8 / M2.110: a confirmed 401 on a protected request ends the session
    // in the UI: drop the cached session and every private query, then go to
    // /login keeping only a safe return path.
    setUnauthorizedHandler(() => {
      setSessionState(queryClient, { status: 'unauthenticated' })
      clearPrivateData(queryClient)
      const { pathname, search, hash } = window.location
      void router.navigate(loginPathFor(`${pathname}${search}${hash}`), {
        replace: true,
      })
    })
    return () => setUnauthorizedHandler(null)
  }, [queryClient, router])

  return (
    <AppErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <ShellProvider>
          <ToastProvider>
            <RouterProvider router={router} />
          </ToastProvider>
        </ShellProvider>
      </QueryClientProvider>
    </AppErrorBoundary>
  )
}
