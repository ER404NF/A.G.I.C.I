import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { mockApi } from '../../test/mock-api'
import { renderPage } from '../../test/render-page'
import { DemoPage } from './demo-page'

const wallet = (id: string, name: string, over: Record<string, unknown> = {}) => ({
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
  ...over,
})

function routes(extra: Record<string, never> | Record<string, unknown> = {}) {
  return mockApi({
    'GET /api/v1/demo/wallets': {
      status: 200,
      body: { wallets: [wallet('a', 'Alpha'), wallet('b', 'Beta')] },
    },
    'GET /api/v1/demo/wallets/archived': {
      status: 200,
      body: { wallets: [wallet('z', 'Old one', { archived: true })] },
    },
    'GET /api/v1/demo/wallets/a': {
      status: 200,
      body: { ...wallet('a', 'Alpha'), positions: [], orders: [] },
    },
    'GET /api/v1/demo/wallets/b': {
      status: 200,
      body: { ...wallet('b', 'Beta'), positions: [], orders: [] },
    },
    ...(extra as Record<string, never>),
  })
}

describe('wallet tabs', () => {
  it('shows one tab per wallet and switches between them', async () => {
    routes()
    renderPage(<DemoPage />)
    const tabs = await screen.findAllByRole('tab')
    // a tab list may hold only tabs
    expect(within(screen.getByRole('tablist')).queryByRole('button')).toBeNull()
    expect(tabs.map((t) => t.textContent)).toEqual(['Alpha', 'Beta'])
    expect(tabs[0]?.getAttribute('aria-selected')).toBe('true')
    await userEvent.click(tabs[1] as HTMLElement)
    expect(tabs[1]?.getAttribute('aria-selected')).toBe('true')
  })

  it('opens the new wallet form from the plus tab', async () => {
    routes()
    renderPage(<DemoPage />)
    expect(screen.queryByRole('form', { name: 'New virtual wallet' })).toBeNull()
    await userEvent.click(await screen.findByRole('button', { name: 'Add a wallet' }))
    expect(screen.getByRole('form', { name: 'New virtual wallet' })).toBeTruthy()
  })

  it('renames the open wallet', async () => {
    const calls = routes({
      'PATCH /api/v1/demo/wallets/a': { status: 200, body: wallet('a', 'Renamed') },
    })
    renderPage(<DemoPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Rename wallet' }))
    const field = screen.getByLabelText('Wallet name')
    await userEvent.clear(field)
    await userEvent.type(field, 'Renamed')
    await userEvent.click(screen.getByRole('button', { name: 'Save name' }))
    const patch = calls.find((c) => c.method === 'PATCH')
    expect(await patch?.request.json()).toEqual({ name: 'Renamed' })
  })

  it('moves a wallet by sending the whole new order', async () => {
    const calls = routes({
      'POST /api/v1/demo/wallets/reorder': {
        status: 200,
        body: { wallets: [wallet('b', 'Beta'), wallet('a', 'Alpha')] },
      },
    })
    renderPage(<DemoPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Move wallet right' }))
    const post = calls.find((c) => c.path === '/api/v1/demo/wallets/reorder')
    expect(await post?.request.json()).toEqual({ wallet_ids: ['b', 'a'] })
  })

  it('cannot move the first wallet left', async () => {
    routes()
    renderPage(<DemoPage />)
    const left = await screen.findByRole('button', { name: 'Move wallet left' })
    expect((left as HTMLButtonElement).disabled).toBe(true)
  })

  it('archives the open wallet and shows the server refusal in words', async () => {
    routes({
      'POST /api/v1/demo/wallets/a/archive': {
        status: 409,
        body: {
          error: {
            code: 'CONFLICT',
            message: "close this wallet's positions and cancel its working orders first",
          },
        },
      },
    })
    renderPage(<DemoPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Archive wallet' }))
    expect((await screen.findByRole('alert')).textContent).toContain('close this wallet')
  })

  it('lists archived wallets and restores one', async () => {
    const calls = routes({
      'POST /api/v1/demo/wallets/z/restore': { status: 200, body: wallet('z', 'Old one') },
    })
    renderPage(<DemoPage />)
    await userEvent.click(await screen.findByText(/Archived wallets \(1\)/))
    await userEvent.click(screen.getByRole('button', { name: 'Restore Old one' }))
    expect(calls.some((c) => c.path === '/api/v1/demo/wallets/z/restore')).toBe(true)
  })
})
