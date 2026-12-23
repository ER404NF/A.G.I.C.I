import { QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import type { ReactElement } from 'react'
import { MemoryRouter } from 'react-router'
import { createAppQueryClient } from '../app/create-app'

// A page on its own, with the app's query client and a router. Each test starts with a new client.
export function renderPage(page: ReactElement) {
  return render(
    <QueryClientProvider client={createAppQueryClient()}>
      <MemoryRouter>{page}</MemoryRouter>
    </QueryClientProvider>,
  )
}
