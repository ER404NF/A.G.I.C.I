import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { restartApp } from '../../services/setup.service'
import { mockApi, type MockResponder } from '../../test/mock-api'
import { renderPage } from '../../test/render-page'
import { SetupCheck } from './setup-check'

const MARKET = {
  id: 'us_market',
  title: 'US market data (Alpaca)',
  unlocks: 'US stock and ETF data',
  cost: 'Free key',
  state: 'NEEDS_ACTION',
  env_vars: ['FIELD_A', 'FIELD_B'],
  steps: ['Create a free account.', 'Enter it here and save.'],
  url: 'https://alpaca.markets',
  note: null,
}
const LIST = {
  ...MARKET,
  id: 'instruments',
  title: 'Instrument list',
  state: 'READY',
  env_vars: [],
}
const STOCKS = {
  ...MARKET,
  id: 'us_stocks',
  title: 'US stocks',
  cost: 'Not available',
  state: 'NOT_BUILT',
  env_vars: [],
  steps: ['Nothing to do.'],
  url: null,
  note: 'US stocks: not available in this version.',
}

function keys(configured: boolean) {
  const field = (name: string, label: string) => ({ name, label, secret: true, configured })
  return {
    status: 200,
    body: {
      desktop: true,
      items: [
        { id: 'us_market', fields: [field('FIELD_A', 'Key ID'), field('FIELD_B', 'Secret key')] },
        { id: 'ai_nvidia', fields: [field('FIELD_C', 'API key')] },
      ],
    },
  }
}

function open(routes: Record<string, MockResponder>) {
  const calls = mockApi({
    'GET /api/v1/setup': { status: 200, body: { needs_action: 2, items: [LIST, STOCKS, MARKET] } },
    'GET /api/v1/setup/keys': keys(false),
    'GET /api/v1/local-ai': { status: 503 },
    ...routes,
  })
  renderPage(<SetupCheck />)
  return calls
}

afterEach(() => vi.useRealTimers())

describe('setup check in the installed app', () => {
  it('saves a key, clears the form and asks for a restart', async () => {
    let saved = false
    const calls = open({
      'GET /api/v1/setup/keys': () => keys(saved),
      'POST /api/v1/setup/keys/us_market': () => {
        saved = true
        return { status: 200, body: { restart_required: true } }
      },
    })
    const user = userEvent.setup()
    const form = await screen.findByRole('form', { name: MARKET.title })
    const save = within(form).getByRole('button', { name: 'Save' }) as HTMLButtonElement
    const secret = within(form).getByLabelText('Secret key') as HTMLInputElement
    expect(secret.type).toBe('password')
    await user.type(within(form).getByLabelText('Key ID'), 'id-1')
    expect(save.disabled).toBe(true) // both fields are needed
    await user.type(secret, 'typed-secret')
    await user.click(save)

    expect(await screen.findByRole('button', { name: 'Restart now' })).toBeTruthy()
    expect(await screen.findAllByText('Your key is saved on this computer.')).toBeTruthy()
    const sent = calls.find((c) => c.method === 'POST')
    expect(await sent?.request.json()).toEqual({
      values: { FIELD_A: 'id-1', FIELD_B: 'typed-secret' },
    })
    expect(document.body.innerHTML).not.toContain('typed-secret')
  })

  it('shows no file, terminal or variable name', async () => {
    open({})
    await screen.findByRole('form', { name: MARKET.title })
    expect(document.body.textContent).not.toMatch(/\.env|terminal|FIELD_A/)
  })

  it('keeps what was typed when the server refuses it', async () => {
    open({
      'POST /api/v1/setup/keys/us_market': {
        status: 422,
        body: { error: { code: 'VALIDATION_ERROR', message: 'Key ID does not look like a key.' } },
      },
    })
    const user = userEvent.setup()
    const form = await screen.findByRole('form', { name: MARKET.title })
    await user.type(within(form).getByLabelText('Key ID'), 'x')
    await user.type(within(form).getByLabelText('Secret key'), 'y')
    await user.click(within(form).getByRole('button', { name: 'Save' }))
    expect(await within(form).findByText('Key ID does not look like a key.')).toBeTruthy()
    expect((within(form).getByLabelText('Key ID') as HTMLInputElement).value).toBe('x')
    expect(screen.queryByRole('button', { name: 'Restart now' })).toBeNull()
  })

  it('replaces with an empty form and removes only after a second click', async () => {
    const calls = open({
      'GET /api/v1/setup/keys': keys(true),
      'POST /api/v1/setup/keys/us_market/remove': {
        status: 200,
        body: { restart_required: true },
      },
    })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: `Replace: ${MARKET.title}` }))
    const form = screen.getByRole('form', { name: MARKET.title })
    expect((within(form).getByLabelText('Key ID') as HTMLInputElement).value).toBe('')
    await user.click(within(form).getByRole('button', { name: 'Cancel' }))

    await user.click(screen.getByRole('button', { name: `Remove: ${MARKET.title}` }))
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    await user.click(screen.getByRole('button', { name: 'Yes, remove' }))
    expect(await screen.findByRole('button', { name: 'Restart now' })).toBeTruthy()
  })

  it('says what is not in this version, with nothing to fill in or load', async () => {
    open({})
    const row = (await screen.findByRole('heading', { name: 'US stocks' })).closest('li')
    expect(
      within(row as HTMLElement).getByText('US stocks: not available in this version.'),
    ).toBeTruthy()
    expect(within(row as HTMLElement).queryByRole('button')).toBeNull()
    expect(within(row as HTMLElement).queryByText(/Unlocks/)).toBeNull()
    expect(screen.queryByRole('button', { name: /load|update the/i })).toBeNull()
    expect(screen.queryByText('Instrument list')).toBeNull()
  })
})

describe('restarting the app', () => {
  async function run(ready: MockResponder, restart: MockResponder = { status: 202, body: {} }) {
    vi.useFakeTimers()
    mockApi({ 'POST /api/v1/system/restart': restart, 'GET /health/ready': ready })
    let outcome: string | null = null
    void restartApp().then((value) => (outcome = value))
    return {
      after: async (ms: number) => {
        await vi.advanceTimersByTimeAsync(ms)
        return outcome
      },
    }
  }

  it('waits for the app to go away and come back', async () => {
    let asked = 0
    const wait = await run(() => {
      asked += 1
      return asked === 1 || asked > 3 ? { status: 200, body: { status: 'ok' } } : 'network'
    })
    expect(await wait.after(3500)).toBeNull() // the first answer was the old process
    expect(await wait.after(1000)).toBe('back')
  })

  it('gives up after a while, and says when the restart was refused', async () => {
    const wait = await run('network')
    expect(await wait.after(95_000)).toBe('timeout')
    vi.useRealTimers()
    const refused = await run('network', { status: 404 })
    expect(await refused.after(10)).toBe('refused')
  })
})

it('has a restart button that reports success on the page', async () => {
  let gone = true
  open({
    'GET /api/v1/setup/keys': keys(true),
    'POST /api/v1/setup/keys/us_market/remove': { status: 200, body: { restart_required: true } },
    'POST /api/v1/system/restart': { status: 202, body: { restarting: true } },
    'GET /health/ready': () => {
      if (gone) {
        gone = false
        return 'network'
      }
      return { status: 200, body: { status: 'ok' } }
    },
  })
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: `Remove: ${MARKET.title}` }))
  await user.click(screen.getByRole('button', { name: 'Yes, remove' }))
  await user.click(await screen.findByRole('button', { name: 'Restart now' }))
  expect(await screen.findByText(/Restarting/)).toBeTruthy()
  expect(await screen.findByText(/The app has restarted/)).toBeTruthy()
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Restart now' })).toBeNull())
})
