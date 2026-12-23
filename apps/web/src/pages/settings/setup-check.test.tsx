import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'
import { createAppQueryClient } from '../../app/create-app'
import { mockApi } from '../../test/mock-api'
import { SetupBanner } from '../home/setup-banner'
import { SetupCheck } from './setup-check'

const item = (over: Record<string, unknown>) => ({
  id: 'x',
  title: 'US market data (Alpaca)',
  unlocks: 'US stock and ETF data',
  cost: 'Free key',
  state: 'NEEDS_ACTION',
  env_vars: ['ALPACA_API_KEY_ID'],
  steps: ['Create a free account.'],
  url: 'https://alpaca.markets',
  note: null,
  ...over,
})

const NO_KEYS = { status: 200, body: { desktop: false, items: [] } }

function show(needs: number) {
  mockApi({
    'GET /api/v1/setup/keys': NO_KEYS,
    'GET /api/v1/setup': {
      status: 200,
      body: {
        needs_action: needs,
        items: [
          item({}),
          item({ id: 'f', title: 'Forex (Tiingo)', state: 'NOT_BUILT', env_vars: [] }),
        ],
      },
    },
  })
  render(
    <QueryClientProvider client={createAppQueryClient()}>
      <MemoryRouter>
        <SetupCheck />
        <SetupBanner />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('setup check', () => {
  it('lists what each connection unlocks, its state and how to get it', async () => {
    show(1)
    const rows = await screen.findAllByRole('listitem')
    const first = rows[0] as HTMLElement
    expect(within(first).getByText('To do')).toBeTruthy()
    expect(within(first).getByText(/Unlocks: US stock and ETF data/)).toBeTruthy()
    expect(within(first).getByText('ALPACA_API_KEY_ID=')).toBeTruthy()
    expect(within(first).getByRole('link', { name: 'Open alpaca.markets' })).toBeTruthy()
    expect(screen.getByText('Not in this version')).toBeTruthy()
    expect(screen.getByText(/1 step left to unlock your markets/)).toBeTruthy()
  })

  it('says nothing on Home when nothing is left to do', async () => {
    show(0)
    await screen.findByText('Not in this version')
    expect(screen.queryByText(/left to unlock/)).toBeNull()
  })
})
