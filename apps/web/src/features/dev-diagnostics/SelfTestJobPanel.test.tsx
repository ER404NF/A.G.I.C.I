import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { isTerminal } from '../../jobs/queries'
import { fetchMock } from '../../test/setup'
import { SelfTestJobPanel } from './SelfTestJobPanel'

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

function job(status: string, extra: Record<string, unknown> = {}) {
  return {
    id: 'j1',
    job_type: 'system.self_test',
    status,
    priority: 100,
    attempt_count: 0,
    max_attempts: 3,
    result: null,
    error_code: null,
    error_message: null,
    created_at: '2026-01-01T00:00:00Z',
    started_at: null,
    finished_at: null,
    ...extra,
  }
}

function renderPanel() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <SelfTestJobPanel />
    </QueryClientProvider>,
  )
}

describe('SelfTestJobPanel', () => {
  it('submits the job, then polls until it shows succeeded with the worker result', async () => {
    fetchMock
      .mockResolvedValueOnce(json(202, job('queued')))
      .mockResolvedValueOnce(json(200, job('running')))
      .mockResolvedValue(
        json(
          200,
          job('succeeded', {
            result: { echo: 'hello-worker', worker_id: 'w1' },
          }),
        ),
      )
    renderPanel()

    await userEvent.setup().click(screen.getByRole('button', { name: 'Run self-test job' }))

    await waitFor(
      () => expect(screen.getByTestId('job-status').textContent).toContain('succeeded'),
      {
        timeout: 4000,
      },
    )
    expect(screen.getByTestId('job-result').textContent).toContain('"echo": "hello-worker"')

    const submitted = fetchMock.mock.calls[0]?.[0] as Request
    expect(submitted.url).toContain('/api/v1/jobs/self-test')
    expect(submitted.method).toBe('POST')
    expect(await submitted.json()).toEqual({ message: 'hello-worker' })
    expect((fetchMock.mock.calls[1]?.[0] as Request).url).toContain('/api/v1/jobs/j1')
  })

  it('reports a failed job', async () => {
    fetchMock
      .mockResolvedValueOnce(json(202, job('queued')))
      .mockResolvedValue(json(200, job('failed', { error_code: 'HANDLER_ERROR' })))
    renderPanel()

    await userEvent.setup().click(screen.getByRole('button', { name: 'Run self-test job' }))

    expect((await screen.findByRole('alert')).textContent).toContain('HANDLER_ERROR')
  })

  it("shows the server's message when submission is rejected", async () => {
    fetchMock.mockResolvedValue(
      json(401, {
        error: { code: 'AUTH_REQUIRED', message: 'Authentication required.' },
      }),
    )
    renderPanel()

    await userEvent.setup().click(screen.getByRole('button', { name: 'Run self-test job' }))

    expect((await screen.findByRole('alert')).textContent).toBe('Authentication required.')
  })

  it('shows a generic message when the network fails', async () => {
    fetchMock.mockRejectedValue(new TypeError('offline'))
    renderPanel()

    await userEvent.setup().click(screen.getByRole('button', { name: 'Run self-test job' }))

    expect((await screen.findByRole('alert')).textContent).toBe('Could not submit the job.')
  })
})

describe('isTerminal', () => {
  it('treats only finished statuses as terminal', () => {
    expect(['succeeded', 'failed', 'cancelled'].every((s) => isTerminal(s as never))).toBe(true)
    expect(['queued', 'running'].some((s) => isTerminal(s as never))).toBe(false)
  })
})
