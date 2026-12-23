import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { createAppQueryClient } from '../../app/create-app'
import { mockApi } from '../../test/mock-api'
import { LocalAiCard } from './local-ai-card'

const model = (over: Record<string, unknown>) => ({
  tag: 'qwen3:8b',
  name: 'Qwen 3 8B',
  download_gb: 5.23,
  summary: 'Good balance of speed and care for most computers.',
  fit: 'fast',
  recommended: true,
  reason: 'Fits in 8 GB of fast memory.',
  installed: false,
  ...over,
})

const report = (over: Record<string, unknown> = {}) => ({
  ollama_running: true,
  ollama_version: '0.40.22',
  hardware: {
    ram_gb: 8,
    cpu_name: 'Test CPU',
    cpu_cores: 8,
    gpu_name: 'NVIDIA Test',
    vram_gb: 8,
    unified_memory: false,
    disk_free_gb: 200,
  },
  capacity: { chats: 3, browsers: 1, traders: 2, basis: 'graphics memory' },
  models: [
    model({}),
    model({ tag: 'qwen3:32b', name: 'Qwen 3 32B', recommended: false, fit: 'too_big' }),
  ],
  pulls: [],
  ...over,
})

function show(body: unknown) {
  const calls = mockApi({
    'GET /api/v1/local-ai': { status: 200, body },
    'POST /api/v1/local-ai/pulls': {
      status: 202,
      body: { tag: 'qwen3:8b', status: 'starting', percent: null, done: false, error: null },
    },
  })
  render(
    <QueryClientProvider client={createAppQueryClient()}>
      <LocalAiCard />
    </QueryClientProvider>,
  )
  return calls
}

describe('local AI card', () => {
  it('shows the computer, its limits and one recommended model', async () => {
    show(report())
    expect(await screen.findByText('Your computer')).toBeTruthy()
    expect(screen.getByText(/8 GB · NVIDIA Test/)).toBeTruthy()
    expect(screen.getByText(/Nothing in this version uses the model yet/)).toBeTruthy()
    expect(
      screen.getByText(/prepare up to 2 AI traders \(based on its graphics memory\)/),
    ).toBeTruthy()
    const recommended = screen.getAllByRole('list')[0] as HTMLElement
    expect(within(recommended).getByText('Qwen 3 8B')).toBeTruthy()
  })

  it('asks the server to download only when the button is pressed', async () => {
    const calls = show(report())
    const button = await screen.findAllByRole('button', { name: 'Download' })
    await userEvent.click(button[0] as HTMLElement)
    const post = calls.find((c) => c.method === 'POST')
    expect(post?.path).toBe('/api/v1/local-ai/pulls')
    expect(await post?.request.clone().json()).toEqual({ tag: 'qwen3:8b' })
  })

  it('turns Download off for a model that is too big', async () => {
    show(report())
    const buttons = await screen.findAllByRole('button', { name: 'Download' })
    expect((buttons[1] as HTMLButtonElement).disabled).toBe(true)
  })

  it('says so and keeps downloads off when Ollama is not running', async () => {
    show(report({ ollama_running: false, ollama_version: null }))
    expect(await screen.findByText(/Ollama is not running/)).toBeTruthy()
    const buttons = screen.getAllByRole('button', { name: 'Download' })
    expect(buttons.every((b) => (b as HTMLButtonElement).disabled)).toBe(true)
  })

  it('shows a progress bar while a model downloads and blocks a second one', async () => {
    show(
      report({
        pulls: [{ tag: 'qwen3:8b', status: 'pulling', percent: 42.5, done: false, error: null }],
      }),
    )
    const bar = await screen.findByLabelText('Downloading Qwen 3 8B')
    expect((bar as HTMLProgressElement).value).toBe(42.5)
    expect(screen.getByText('42.5%')).toBeTruthy()
    const other = screen.getAllByRole('button', { name: 'Download' })
    expect(other.every((b) => (b as HTMLButtonElement).disabled)).toBe(true)
  })

  it('marks an installed model instead of offering it again', async () => {
    show(report({ models: [model({ installed: true })] }))
    expect(await screen.findByText('Installed')).toBeTruthy()
  })

  it('describes shared memory on a Mac', async () => {
    show(
      report({
        hardware: {
          ram_gb: 16,
          cpu_name: 'Apple',
          cpu_cores: 10,
          gpu_name: 'Apple silicon (shared memory)',
          vram_gb: null,
          unified_memory: true,
          disk_free_gb: 300,
        },
      }),
    )
    expect(await screen.findByText('Shared with the processor')).toBeTruthy()
  })
})
