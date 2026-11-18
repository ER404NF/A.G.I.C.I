import { QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { createAppQueryClient } from '../app/create-app'
import { ShellProvider } from '../app/shell/shell-context'
import { ToastProvider } from '../components/ui/toast'
import { appRoutes } from '../router/router'

// Renders the REAL route table (loaders, layouts, guards) in a memory router
// with one fresh QueryClient per test — the same wiring as production, minus
// the browser History object.
export function renderApp(initialPath: string) {
  const queryClient = createAppQueryClient()
  const router = createMemoryRouter(appRoutes(queryClient), {
    initialEntries: [initialPath],
  })
  const view = render(
    <QueryClientProvider client={queryClient}>
      <ShellProvider>
        <ToastProvider>
          <RouterProvider router={router} />
        </ToastProvider>
      </ShellProvider>
    </QueryClientProvider>,
  )
  return { ...view, router, queryClient }
}
