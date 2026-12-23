import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { mockApi } from '../../test/mock-api'
import { renderPage } from '../../test/render-page'
import { Welcome } from './welcome'

const found = (id: string, symbol: string, type: string) => ({
  instrument_id: id,
  symbol,
  name: symbol,
  instrument_type: type,
  status: 'ACTIVE',
  primary_market: { mic: null, country_code: null },
  test_instrument: false,
  match: { kind: 'SYMBOL' },
})

function open(pairs: ReturnType<typeof found>[]) {
  let configured = false
  const calls = mockApi({
    'GET /api/v1/setup': { status: 200, body: { needs_action: 0, items: [] } },
    'GET /api/v1/setup/keys': () => ({
      status: 200,
      body: {
        desktop: true,
        items: [
          { id: 'forex', fields: [{ name: 'F', label: 'API token', secret: true, configured }] },
        ],
      },
    }),
    'POST /api/v1/setup/keys/forex': () => {
      configured = true
      return { status: 200, body: { restart_required: true } }
    },
    'GET /api/v1/instruments/search': { status: 200, body: { items: pairs, next_cursor: null } },
  })
  renderPage(<Welcome signedIn />)
  return calls
}

describe('welcome', () => {
  it('the token can be skipped, then it leads to EUR/USD, news and watchlists', async () => {
    open([found('ref', 'EUR/USD', 'FX_REFERENCE_PAIR'), found('spot', 'EUR/USD', 'FX_SPOT_PAIR')])
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Next' }))
    await user.click(screen.getByRole('button', { name: 'Skip for now' }))
    const heading = screen.getByRole('heading', { name: 'Try these first' })
    expect(document.activeElement).toBe(heading)
    const chart = await screen.findByRole('link', { name: 'Open EUR/USD' })
    expect(chart.getAttribute('href')).toBe('/app/instrument/spot')
    expect(screen.getByRole('link', { name: 'Read the news' }).getAttribute('href')).toBe(
      '/app/news',
    )
    expect(screen.getByRole('link', { name: 'Make a watchlist' }).getAttribute('href')).toBe(
      '/app/watchlists',
    )
    expect(screen.getByText(/practice orders in wallets and trading by AI are not/)).toBeTruthy()
  })

  it('saves the token, offers the restart and never shows the token again', async () => {
    const calls = open([])
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Next' }))
    const form = await screen.findByRole('form', { name: 'Tiingo token' })
    await user.type(within(form).getByLabelText('API token'), 'typed-token')
    await user.click(within(form).getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('button', { name: 'Restart now' })).toBeTruthy()
    expect(await screen.findByRole('button', { name: 'Next' })).toBeTruthy()
    const sent = calls.find((call) => call.method === 'POST')
    expect(await sent?.request.json()).toEqual({ values: { F: 'typed-token' } })
    expect(document.body.innerHTML).not.toContain('typed-token')
  })
})
