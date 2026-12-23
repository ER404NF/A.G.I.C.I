import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'
import { mockApi } from '../../test/mock-api'
import { createAppQueryClient } from '../../app/create-app'
import { DemoPage } from './demo-page'

const WALLET = {
  wallet_id: 'w1',
  name: 'Practice',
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
}

const adapter = {
  search: async () => [
    {
      instrumentId: 'i1',
      symbol: 'BTC-USD',
      displayName: 'Bitcoin',
      instrumentType: 'CRYPTO_SPOT_PAIR',
      marketMic: null,
      countryCode: null,
      status: 'ACTIVE',
      testInstrument: false,
      matchKind: 'SYMBOL',
    },
  ],
}

const source = (state: 'READY' | 'NOT_BUILT') => ({
  'GET /api/v1/setup': {
    status: 200,
    body: {
      needs_action: 0,
      items: [
        {
          id: 'crypto',
          title: 'Crypto prices',
          unlocks: '',
          cost: '',
          state,
          env_vars: [],
          steps: [],
          url: null,
          note: null,
        },
      ],
    },
  },
  'GET /api/v1/setup/keys': { status: 200, body: { desktop: true, items: [] } },
})

describe('demo trading', () => {
  it('says it is paper money, shows the quote and sends an order sized by money', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      ...source('READY'),
      'GET /api/v1/demo/wallets': { status: 200, body: { wallets: [WALLET] } },
      'GET /api/v1/demo/wallets/w1': {
        status: 200,
        body: { ...WALLET, positions: [], orders: [] },
      },
      'GET /api/v1/demo/quotes/i1': {
        status: 200,
        body: { bid: '99', ask: '100', at: '2026-12-13T09:00:00Z', fresh: true },
      },
      'POST /api/v1/demo/wallets/w1/orders': {
        status: 200,
        body: {
          order_id: 'o1',
          instrument_id: 'i1',
          symbol: 'BTC-USD',
          side: 'BUY',
          order_type: 'MARKET',
          quantity: '10',
          limit_price: null,
          stop_price: null,
          stop_loss: null,
          take_profit: null,
          reduce_only: false,
          status: 'FILLED',
          reject_reason: null,
          reject_detail: null,
          fill_price: '100',
          created_at: '2026-12-13T09:00:00Z',
        },
      },
    })
    render(
      <QueryClientProvider client={createAppQueryClient()}>
        <MemoryRouter>
          <DemoPage adapter={adapter} />
        </MemoryRouter>
      </QueryClientProvider>,
    )

    expect(screen.getByText(/PAPER · virtual money/)).toBeTruthy()
    const ticket = await screen.findByRole('region', { name: 'Order' })
    const buy = within(ticket).getByRole('button', { name: 'Buy' }) as HTMLButtonElement
    expect(buy.disabled).toBe(true)
    await user.type(within(ticket).getByLabelText('Instrument'), 'btc')
    await user.click(within(ticket).getByRole('button', { name: 'Search' }))
    await user.click(await within(ticket).findByRole('button', { name: /^BTC-USD/ }))
    expect(await within(ticket).findByText('sell 99 · buy 100')).toBeTruthy()
    await user.type(within(ticket).getByLabelText('Amount (USD)'), '10')
    expect(within(ticket).getByText(/position worth about 1,000 USD/)).toBeTruthy()
    await user.click(buy)

    expect(await within(ticket).findByText('Filled 10 BTC-USD at 100')).toBeTruthy()
    const sent = calls.find((c) => c.path === '/api/v1/demo/wallets/w1/orders')
    expect(await sent?.request.clone().json()).toMatchObject({
      instrument_id: 'i1',
      side: 'BUY',
      margin: '10',
      order_type: 'MARKET',
    })
  })

  function open(routes: Parameters<typeof mockApi>[0]) {
    const order = {
      order_id: 'o1',
      instrument_id: 'i1',
      symbol: 'BTC-USD',
      side: 'BUY',
      order_type: 'MARKET',
      quantity: '10',
      reduce_only: false,
      status: 'FILLED',
      fill_price: '100',
      created_at: '2026-12-13T09:00:00Z',
    }
    const position = {
      instrument_id: 'i1',
      symbol: 'BTC-USD',
      quantity: '10',
      average_price: '100',
      price: null,
      unrealized: '0.00',
      margin: '10.00',
      stale: true,
    }
    mockApi({
      'GET /api/v1/demo/wallets': { status: 200, body: { wallets: [WALLET] } },
      'GET /api/v1/demo/wallets/w1': {
        status: 200,
        body: { ...WALLET, positions: [position], orders: [order] },
      },
      ...routes,
    })
    const client = createAppQueryClient()
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <DemoPage adapter={adapter} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    return client
  }

  it('hides the order form without a price source, and brings it back when one is ready', async () => {
    let state: 'READY' | 'NOT_BUILT' = 'NOT_BUILT'
    const client = open({
      ...source('NOT_BUILT'),
      'GET /api/v1/setup': () => source(state)['GET /api/v1/setup'],
    })
    expect(await screen.findByText('Practice orders are not in this version')).toBeTruthy()
    const positions = await screen.findByRole('region', { name: 'Positions' })
    expect(within(positions).getByText('BTC-USD')).toBeTruthy()
    expect(screen.getByText('BUY 10 BTC-USD')).toBeTruthy()
    expect(screen.getByText('Equity (USD)')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Save limits' })).toBeTruthy()
    expect(screen.queryByRole('region', { name: 'Order' })).toBeNull()
    expect(
      screen.queryByRole('button', { name: /^(Buy|Sell|Search|Stop all new orders)$/ }),
    ).toBeNull()

    state = 'READY'
    await client.invalidateQueries()
    expect(await screen.findByRole('region', { name: 'Order' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Stop all new orders' })).toBeTruthy()
    expect(screen.queryByText('Practice orders are not in this version')).toBeNull()
  })

  it('says why orders are off when the price sources cannot be checked', async () => {
    open({ ...source('READY'), 'GET /api/v1/setup': { status: 503 } })
    expect(
      await screen.findByText(/could not check its price sources/, {}, { timeout: 5000 }),
    ).toBeTruthy()
    expect(screen.queryByRole('region', { name: 'Order' })).toBeNull()
  })
})
