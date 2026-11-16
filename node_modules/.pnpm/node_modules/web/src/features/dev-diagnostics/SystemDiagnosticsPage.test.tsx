import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { fetchMock } from '../../test/setup'
import { SystemDiagnosticsPage } from './SystemDiagnosticsPage'

function renderWithQueryClient() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <SystemDiagnosticsPage />
    </QueryClientProvider>,
  )
}

describe('SystemDiagnosticsPage', () => {
  it('shows a loading state, then the real system info once it resolves', async () => {
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({ app: 'trading-platform', environment: 'test' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    renderWithQueryClient()
    expect(screen.getByText('Loading…')).toBeTruthy()

    await waitFor(() => expect(screen.queryByText('Loading…')).toBeNull())
    expect(screen.getByText(/"app": "trading-platform"/)).toBeTruthy()
  })

  it('shows an error state when the request fails', async () => {
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({ error: { code: 'INTERNAL_ERROR', message: 'boom' } }), {
        status: 500,
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    renderWithQueryClient()
    await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy())
  })
})
