import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { mockApi } from '../../test/mock-api'
import { renderPage } from '../../test/render-page'
import { TradersPage } from './traders-page'

const trader = (over: Record<string, unknown> = {}) => ({
  trader_id: 't1',
  name: 'Alpha',
  wallet_id: 'w1',
  wallet_name: 'Practice',
  model_tag: 'qwen3:8b',
  model_name: 'Qwen 3 8B',
  playbook: 'Be careful.',
  status: 'ACTIVE',
  created_at: '2026-12-20T10:00:00Z',
  retired_at: null,
  ...over,
})

const wallet = (id: string, name: string) => ({
  wallet_id: id,
  name,
  environment: 'PAPER',
  currency: 'USD',
  initial_balance: '1000.00',
  balance: '1000.00',
  equity: '1000.00',
  used_margin: '0.00',
  free_margin: '1000.00',
  today: '0.00',
  leverage: 100,
  max_order_value: '5000',
  max_daily_loss: '200',
  halted: false,
  ready: true,
  archived: false,
})

const history = {
  initial_balance: '1000.00',
  equity: '1042.50',
  result: '42.50',
  realized: '42.50',
  orders: 6,
  filled: 4,
  rejected: 1,
  canceled: 1,
  working: 0,
  open_positions: 0,
  first_order_at: null,
  last_order_at: null,
}

const local = {
  ollama_running: true,
  ollama_version: '0.40',
  hardware: {
    ram_gb: 8,
    cpu_name: 'cpu',
    cpu_cores: 8,
    gpu_name: 'gpu',
    vram_gb: 8,
    unified_memory: false,
    disk_free_gb: 100,
  },
  capacity: { chats: 3, browsers: 1, traders: 2, basis: 'graphics memory' },
  models: [
    {
      tag: 'qwen3:8b',
      name: 'Qwen 3 8B',
      download_gb: 5.2,
      summary: 's',
      fit: 'fast',
      recommended: true,
      reason: 'r',
      installed: false,
    },
  ],
  pulls: [],
}

function routes(extra: Record<string, unknown> = {}, live = [trader()], limit = 2) {
  return mockApi({
    'GET /api/v1/ai-traders': {
      status: 200,
      body: { traders: live, limit, live: live.length },
    },
    'GET /api/v1/ai-traders/retired': { status: 200, body: { traders: [], limit, live: 0 } },
    'GET /api/v1/demo/wallets': {
      status: 200,
      body: { wallets: [wallet('w1', 'Practice'), wallet('w2', 'Second')] },
    },
    'GET /api/v1/local-ai': { status: 200, body: local },
    ...(extra as Record<string, never>),
  })
}

describe('AI traders page', () => {
  it('says it is paper money and that traders do not trade yet', async () => {
    routes()
    renderPage(<TradersPage />)
    expect(
      await screen.findByText(/prepare an AI trader here, but it does not trade in this version/),
    ).toBeTruthy()
    expect(screen.getByText(/PAPER · each trader gets its own virtual wallet/)).toBeTruthy()
    expect(await screen.findByText('1 of 2 traders prepared on this computer.')).toBeTruthy()
    const form = screen.getByRole('form', { name: 'New AI trader' })
    expect(within(form).getByText(/saved, but it does not trade in this version/)).toBeTruthy()
  })

  it('creates a trader on a free wallet with the recommended model', async () => {
    const calls = routes({
      'POST /api/v1/ai-traders': { status: 201, body: trader({ trader_id: 't2', name: 'Beta' }) },
    })
    renderPage(<TradersPage />)
    const form = await screen.findByRole('form', { name: 'New AI trader' })
    await userEvent.type(within(form).getByLabelText('Name'), 'Beta')
    await userEvent.click(within(form).getByRole('button', { name: 'Create trader' }))
    const post = calls.find((c) => c.method === 'POST')
    expect(await post?.request.json()).toEqual({
      name: 'Beta',
      wallet_id: 'w2', // w1 already has a trader, so only w2 is offered
      model_tag: 'qwen3:8b',
      playbook: '',
    })
  })

  it('turns creating off when the computer is at its limit', async () => {
    routes({}, [trader(), trader({ trader_id: 't2', wallet_id: 'w2' })], 2)
    renderPage(<TradersPage />)
    expect(await screen.findByText(/This computer is at its limit/)).toBeTruthy()
    const create = screen.getByRole('button', { name: 'Create trader' })
    expect((create as HTMLButtonElement).disabled).toBe(true)
  })

  it.each(['ACTIVE', 'PAUSED'])('never looks as if a trader runs (%s)', async (status) => {
    routes({}, [trader({ status })])
    renderPage(<TradersPage />)
    expect(await screen.findByText('· Prepared, not trading')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /pause|resume|start/i })).toBeNull()
    expect(document.body.textContent).not.toMatch(/\bActive\b|\bPaused\b|in use/)
  })

  it('retires in three steps and sends the lessons and playbook', async () => {
    const calls = routes({
      'GET /api/v1/ai-traders/t1/retirement-review': {
        status: 200,
        body: { trader: trader(), history, can_retire: true, blocker: null },
      },
      'POST /api/v1/ai-traders/t1/retire': {
        status: 200,
        body: {
          trader: trader({ status: 'RETIRED' }),
          history,
          lessons: 'x',
          playbook_before: '',
          playbook_after: '',
          retired_at: '2026-12-20T12:00:00Z',
        },
      },
    })
    renderPage(<TradersPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Retire' }))
    expect(await screen.findByText(/step 1 of 3/)).toBeTruthy()
    expect(await screen.findByText('1042.50')).toBeTruthy() // its history, step 1
    await userEvent.click(screen.getByRole('button', { name: 'Next: lessons' }))
    const next = screen.getByRole('button', { name: 'Next: playbook' })
    expect((next as HTMLButtonElement).disabled).toBe(true) // lessons are required
    await userEvent.type(screen.getByLabelText(/what did this trader learn/), 'Sized too big.')
    await userEvent.click(next)
    const playbook = screen.getByLabelText(/update the playbook/)
    await userEvent.clear(playbook)
    await userEvent.type(playbook, 'Risk 1% a trade.')
    await userEvent.click(screen.getByRole('button', { name: 'Retire Alpha' }))
    const post = calls.find((c) => c.path === '/api/v1/ai-traders/t1/retire')
    expect(await post?.request.json()).toEqual({
      lessons: 'Sized too big.',
      playbook: 'Risk 1% a trade.',
    })
  })

  it('will not go past step 1 while the wallet still has positions', async () => {
    routes({
      'GET /api/v1/ai-traders/t1/retirement-review': {
        status: 200,
        body: {
          trader: trader(),
          history: { ...history, open_positions: 1 },
          can_retire: false,
          blocker: 'Close its positions and cancel its working orders first.',
        },
      },
    })
    renderPage(<TradersPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Retire' }))
    expect((await screen.findByRole('alert')).textContent).toContain('Close its positions')
    const next = screen.getByRole('button', { name: 'Next: lessons' })
    expect((next as HTMLButtonElement).disabled).toBe(true)
  })

  it('shows a retired trader record with its lessons', async () => {
    routes({
      'GET /api/v1/ai-traders/retired': {
        status: 200,
        body: { traders: [trader({ status: 'RETIRED' })], limit: 2, live: 1 },
      },
      'GET /api/v1/ai-traders/t1/retirement': {
        status: 200,
        body: {
          trader: trader({ status: 'RETIRED' }),
          history,
          lessons: 'Sized too big.',
          playbook_before: '',
          playbook_after: 'Risk 1%.',
          retired_at: '2026-12-20T12:00:00Z',
        },
      },
    })
    renderPage(<TradersPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Show record' }))
    expect(await screen.findByText('Sized too big.')).toBeTruthy()
    expect(screen.getByText('Risk 1%.')).toBeTruthy()
  })
})
