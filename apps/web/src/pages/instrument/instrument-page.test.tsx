import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { setFixtureModeForTests } from '../../services/saved.service'
import { mockApi, SIGNED_IN, type MockResponder } from '../../test/mock-api'
import { renderApp } from '../../test/render-with-providers'
import { DESKTOP, setViewport } from '../../test/viewport'

// The fundamentals panel has its own tests and its own requests.
vi.mock('../../features/fundamentals/components/fundamentals-panel', () => ({
  FundamentalsPanel: ({ issuers }: { issuers: unknown[] }) => (
    <div data-testid="fundamentals-panel">{issuers.length} issuer(s)</div>
  ),
}))

// The events panel has its own tests and its own requests.
vi.mock('../../features/events/components/instrument-events-panel', () => ({
  InstrumentEventsPanel: ({ instrumentId }: { instrumentId: string }) => (
    <div data-testid="events-panel">{instrumentId}</div>
  ),
}))

// The real chart needs a canvas, which jsdom does not have; it has its own tests.
vi.mock('../../features/chart/components/price-chart', () => ({
  PriceChart: (props: {
    symbol: string
    instrumentType?: string
    venueMic?: string | null
    initialTimeframe?: string
    route?: { timeframe: string | null; session: string | null; scale: string | null }
    onRouteChange?: (change: Record<string, string>) => void
    locked?: ReactNode
  }) => (
    <>
      <div
        data-testid="price-chart"
        data-props={JSON.stringify({
          type: props.instrumentType,
          mic: props.venueMic,
          tf: props.initialTimeframe,
          route: props.route,
        })}
      >
        {props.symbol}
      </div>
      {props.locked}
      <button onClick={() => props.onRouteChange?.({ timeframe: '5m' })}>route-5m</button>
      <button onClick={() => props.onRouteChange?.({ scale: 'LOG' })}>route-log</button>
      <button
        onClick={() => {
          // two changes in one moment: the second runs before React re-renders with the first
          props.onRouteChange?.({ timeframe: '5m' })
          props.onRouteChange?.({ scale: 'LOG' })
        }}
      >
        route-5m-and-log
      </button>
    </>
  ),
}))

vi.mock('../../features/chart/components/reference-chart', () => ({
  ReferenceChart: ({ symbol, instrumentType }: { symbol: string; instrumentType: string }) => (
    <div data-testid="reference-chart">
      {symbol}|{instrumentType}
    </div>
  ),
}))

const ID = '11111111-1111-4111-8111-111111111111'

const CAPABILITIES: MockResponder = { status: 200, body: { capabilities: [] } }

function detail(overrides: Record<string, unknown> = {}) {
  return {
    instrument_id: ID,
    symbol: 'AAPL',
    name: 'Apple Inc.',
    instrument_type: 'EQUITY_COMMON',
    status: 'ACTIVE',
    test_instrument: false,
    currency: null,
    venue: {
      mic: 'XNAS',
      name: 'NASDAQ Stock Market',
      country_code: 'US',
      lifecycle_status: 'ACTIVE',
    },
    aliases: [
      {
        alias_type: 'LISTING_SYMBOL',
        value: 'AAPL',
        valid_from: null,
        valid_to: null,
        is_primary: true,
      },
      {
        alias_type: 'FORMER_SYMBOL',
        value: 'APPL',
        valid_from: null,
        valid_to: '2001-01-01',
        is_primary: false,
      },
    ],
    identifiers: [{ id_type: 'CUSIP', value: '037833100', source_id: 'sec' }],
    issuers: [
      {
        issuer_id: 'iss-1',
        legal_name: 'Apple Inc.',
        identifiers: [{ id_type: 'SEC_CIK', value: '0000320193', source_id: 'sec' }],
      },
    ],
    providers: [
      {
        provider_id: 'alpaca',
        provider_symbol: 'AAPL',
        provider_status: 'active',
        tradable: true,
        data_available: true,
        last_seen_at: '2026-09-21T09:00:00Z',
      },
    ],
    provenance: {
      classification_source: 'name_rule',
      classification_confidence: 0.9,
      first_seen_at: '2026-09-01T00:00:00Z',
      sources: ['nasdaq_listed'],
    },
    redirected_from: null,
    warnings: [],
    ...overrides,
  }
}

const summary = (id: string, name: string, count: number) => ({
  watchlist_id: id,
  name,
  position: 1024,
  version: 2,
  item_count: count,
  created_at: '2026-09-21T09:00:00Z',
  updated_at: '2026-09-21T09:00:00Z',
})
const listDetail = (id: string, name: string, present: boolean) => ({
  ...summary(id, name, present ? 1 : 0),
  items: present
    ? [
        {
          watchlist_item_id: 'wi',
          instrument_id: ID,
          position: 1024,
          note: null,
          added_at: '2026-09-21T09:00:00Z',
          symbol: 'AAPL',
          name: 'Apple Inc.',
          instrument_type: 'EQUITY_COMMON',
          market_mic: 'XNAS',
          lifecycle_status: 'ACTIVE',
        },
      ]
    : [],
})

const BASE = { ...SIGNED_IN, 'GET /api/v1/meta/capabilities': CAPABILITIES }

beforeEach(() => {
  setFixtureModeForTests('live')
  setViewport(DESKTOP)
})

describe('instrument page (M3.11.7)', () => {
  it('shows identity, symbols, identifiers, issuer, availability and provenance — no market data', async () => {
    mockApi({ ...BASE, [`GET /api/v1/instruments/${ID}`]: { status: 200, body: detail() } })
    renderApp(`/app/instrument/${ID}`)

    expect(await screen.findByRole('heading', { name: 'AAPL', level: 1 })).toBeTruthy()
    const main = within(screen.getByRole('main'))
    expect(main.getByText('Apple Inc.', { selector: 'p' })).toBeTruthy()
    expect(main.getByRole('heading', { name: 'Symbols' })).toBeTruthy()
    expect(main.getByText(/formerly used until 2001-01-01/)).toBeTruthy()
    expect(main.getByText('037833100')).toBeTruthy()
    expect(main.getByText('0000320193')).toBeTruthy()
    expect(main.getByText(/data available · tradable/)).toBeTruthy()
    expect(main.getByText('Type decided by')).toBeTruthy()
    // no score is shown that could be read as a probability
    expect(main.queryByText(/confidence/i)).toBeNull()
    expect(main.getByTestId('price-chart').textContent).toBe('AAPL')
    // news and events are asked for this instrument, under their own heading
    expect(main.getByRole('heading', { name: 'News and events' })).toBeTruthy()
    expect(main.getByTestId('events-panel').textContent).toBe(ID)
    expect(screen.getByRole('main').textContent).not.toMatch(/\$\d|\d+\.\d+%/)
    expect(document.title).toMatch(/^AAPL — /)
  })

  it('states lifecycle, test and merge notices instead of hiding them', async () => {
    mockApi({
      ...BASE,
      [`GET /api/v1/instruments/${ID}`]: {
        status: 200,
        body: detail({
          status: 'DELISTED',
          warnings: ['LIFECYCLE_DELISTED', 'TEST_INSTRUMENT'],
          redirected_from: '22222222-2222-4222-8222-222222222222',
        }),
      },
    })
    renderApp(`/app/instrument/${ID}`)
    expect(await screen.findByText(/This instrument is delisted/)).toBeTruthy()
    expect(screen.getByText(/exchange test issue/)).toBeTruthy()
    expect(screen.getByText(/was merged into this one/)).toBeTruthy()
  })

  it('an unknown or malformed id is "not found", not a crash', async () => {
    mockApi({
      ...BASE,
      [`GET /api/v1/instruments/${ID}`]: {
        status: 404,
        body: { error: { code: 'RESOURCE_NOT_FOUND', message: 'Instrument not found.' } },
      },
      'GET /api/v1/instruments/aapl': {
        status: 422,
        body: { error: { code: 'VALIDATION_ERROR', message: 'bad id' } },
      },
    })
    const first = renderApp(`/app/instrument/${ID}`)
    expect(await screen.findByText('Instrument not found')).toBeTruthy()
    first.unmount()
    renderApp('/app/instrument/aapl')
    expect(await screen.findByText('Instrument not found')).toBeTruthy()
  })

  it('a server error offers a retry that recovers', async () => {
    let calls = 0
    mockApi({
      ...BASE,
      [`GET /api/v1/instruments/${ID}`]: () => {
        calls += 1
        return calls === 1
          ? { status: 500, body: { error: { code: 'INTERNAL_ERROR', message: 'x' } } }
          : { status: 200, body: detail() }
      },
    })
    renderApp(`/app/instrument/${ID}`)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('heading', { name: 'AAPL', level: 1 })).toBeTruthy()
  })
})

describe('save to watchlist (M3.12)', () => {
  function routes(extra: Record<string, MockResponder> = {}) {
    return {
      ...BASE,
      [`GET /api/v1/instruments/${ID}`]: { status: 200, body: detail() },
      'GET /api/v1/watchlists': {
        status: 200,
        body: { watchlists: [summary('w1', 'US Market', 1), summary('w2', 'Forex', 0)] },
      },
      'GET /api/v1/watchlists/w1': { status: 200, body: listDetail('w1', 'US Market', true) },
      'GET /api/v1/watchlists/w2': { status: 200, body: listDetail('w2', 'Forex', false) },
      ...extra,
    }
  }

  async function openDialog() {
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Save to watchlist' }))
    return { user, dialog: await screen.findByRole('dialog', { name: 'Save AAPL to a watchlist' }) }
  }

  it('shows which lists already hold the instrument and adds/removes by instrument id', async () => {
    const calls = mockApi(
      routes({
        'POST /api/v1/watchlists/w2/items': {
          status: 201,
          body: { already_present: false, watchlist_item_id: 'wi2', version: 3 },
        },
        [`DELETE /api/v1/watchlists/w1/items/${ID}`]: { status: 204 },
      }),
    )
    renderApp(`/app/instrument/${ID}`)
    const { user, dialog } = await openDialog()
    const d = within(dialog)

    expect(await d.findByText(/saved here/)).toBeTruthy()
    await user.click(d.getByRole('button', { name: 'Add AAPL to Forex' }))
    await waitFor(() =>
      expect(
        calls.some((c) => c.method === 'POST' && c.path === '/api/v1/watchlists/w2/items'),
      ).toBe(true),
    )
    const post = calls.find((c) => c.method === 'POST' && c.path.endsWith('/w2/items'))!
    expect(await post.request.clone().json()).toEqual({ instrument_id: ID }) // id, never a ticker

    await user.click(d.getByRole('button', { name: 'Remove AAPL from US Market' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path.endsWith(`/w1/items/${ID}`))).toBe(
        true,
      ),
    )
  })

  it('creates a list and adds the instrument to it', async () => {
    const calls = mockApi(
      routes({
        'POST /api/v1/watchlists': { status: 201, body: summary('w3', 'Very Important', 0) },
        'POST /api/v1/watchlists/w3/items': {
          status: 201,
          body: { already_present: false, watchlist_item_id: 'wi3', version: 2 },
        },
      }),
    )
    renderApp(`/app/instrument/${ID}`)
    const { user, dialog } = await openDialog()
    const submit = within(dialog).getByRole('button', { name: 'Create and add' })
    expect((submit as HTMLButtonElement).disabled).toBe(true) // empty name
    await user.type(within(dialog).getByLabelText('New watchlist'), 'Very Important')
    await user.click(submit)
    await waitFor(() =>
      expect(calls.some((c) => c.path === '/api/v1/watchlists/w3/items')).toBe(true),
    )
    const create = calls.find((c) => c.method === 'POST' && c.path === '/api/v1/watchlists')!
    expect(await create.request.clone().json()).toEqual({ name: 'Very Important' })
  })

  it('reports a duplicate name and other failures inline, never silently', async () => {
    mockApi(
      routes({
        'POST /api/v1/watchlists': {
          status: 409,
          body: { error: { code: 'CONFLICT', message: 'dup' } },
        },
        'POST /api/v1/watchlists/w2/items': {
          status: 500,
          body: { error: { code: 'INTERNAL_ERROR', message: 'x' } },
        },
      }),
    )
    renderApp(`/app/instrument/${ID}`)
    const { user, dialog } = await openDialog()
    const d = within(dialog)
    await user.type(await d.findByLabelText('New watchlist'), 'Forex')
    await user.click(d.getByRole('button', { name: 'Create and add' }))
    expect(await d.findByText('You already have a watchlist with that name.')).toBeTruthy()

    await user.click(await d.findByRole('button', { name: 'Add AAPL to Forex' }))
    expect(await d.findByText('Could not save the change. Nothing was changed.')).toBeTruthy()
  })

  it('a user with no lists is told to create one', async () => {
    mockApi({
      ...BASE,
      [`GET /api/v1/instruments/${ID}`]: { status: 200, body: detail() },
      'GET /api/v1/watchlists': { status: 200, body: { watchlists: [] } },
    })
    renderApp(`/app/instrument/${ID}`)
    const { dialog } = await openDialog()
    expect(await within(dialog).findByText(/You have no watchlists yet/)).toBeTruthy()
  })

  it('an unavailable watchlist service is stated and changes nothing', async () => {
    mockApi({
      ...BASE,
      [`GET /api/v1/instruments/${ID}`]: { status: 200, body: detail() },
      'GET /api/v1/watchlists': {
        status: 500,
        body: { error: { code: 'INTERNAL_ERROR', message: 'x' } },
      },
    })
    renderApp(`/app/instrument/${ID}`)
    const { dialog } = await openDialog()
    expect(await within(dialog).findByText(/temporarily unavailable/)).toBeTruthy()
  })
})

describe('chart route state (05-B3, 05-B17)', () => {
  const chartProps = (): {
    type: string
    mic: string
    tf: string
    route: { timeframe: string | null; session: string | null; scale: string | null }
  } => JSON.parse(screen.getByTestId('price-chart').dataset.props ?? '{}')

  it('hands the chart its market and the route it was opened with', async () => {
    mockApi({ ...BASE, [`GET /api/v1/instruments/${ID}`]: { status: 200, body: detail() } })
    renderApp(`/app/instrument/${ID}?tf=15m&session=extended&scale=log`)
    await screen.findByTestId('price-chart')
    expect(chartProps()).toEqual({
      type: 'EQUITY_COMMON',
      mic: 'XNAS',
      tf: '15m',
      route: { timeframe: '15m', session: 'EXTENDED', scale: 'LOG' },
    })
  })

  it('ignores values it does not know instead of passing them on', async () => {
    mockApi({ ...BASE, [`GET /api/v1/instruments/${ID}`]: { status: 200, body: detail() } })
    renderApp(`/app/instrument/${ID}?tf=7m&session=WHENEVER&scale=SIDEWAYS`)
    await screen.findByTestId('price-chart')
    expect(chartProps().route).toEqual({ timeframe: null, session: null, scale: null })
  })

  it('writes a chart change into the address without adding a history entry', async () => {
    mockApi({ ...BASE, [`GET /api/v1/instruments/${ID}`]: { status: 200, body: detail() } })
    const { router } = renderApp(`/app/instrument/${ID}`)
    await screen.findByTestId('price-chart')
    const entries = router.state.historyAction
    await userEvent.click(screen.getByRole('button', { name: 'route-5m' }))
    await waitFor(() => expect(router.state.location.search).toBe('?tf=5m'))
    await userEvent.click(screen.getByRole('button', { name: 'route-log' }))
    await waitFor(() => expect(router.state.location.search).toBe('?tf=5m&scale=log'))
    expect(router.state.historyAction).toBe('REPLACE')
    expect(entries).not.toBe('REPLACE') // the first navigation was a push; the chart only replaced
  })

  it('keeps both of two chart changes made in the same moment', async () => {
    mockApi({ ...BASE, [`GET /api/v1/instruments/${ID}`]: { status: 200, body: detail() } })
    const { router } = renderApp(`/app/instrument/${ID}`)
    await screen.findByTestId('price-chart')
    await userEvent.click(screen.getByRole('button', { name: 'route-5m-and-log' }))
    await waitFor(() => expect(router.state.location.search).toBe('?tf=5m&scale=log'))
  })

  it('builds a later change on the address the user navigated to meanwhile', async () => {
    mockApi({ ...BASE, [`GET /api/v1/instruments/${ID}`]: { status: 200, body: detail() } })
    const { router } = renderApp(`/app/instrument/${ID}?tf=15m`)
    await screen.findByTestId('price-chart')
    await userEvent.click(screen.getByRole('button', { name: 'route-log' }))
    await waitFor(() => expect(router.state.location.search).toBe('?tf=15m&scale=log'))
    await router.navigate(`/app/instrument/${ID}?tf=1h`) // Back, a link, a pasted address...
    await waitFor(() => expect(chartProps().route).toMatchObject({ timeframe: '1h' })) // rendered
    await userEvent.click(screen.getByRole('button', { name: 'route-log' }))
    await waitFor(() => expect(router.state.location.search).toBe('?tf=1h&scale=log'))
  })
})

describe('which chart an instrument gets (05-B9)', () => {
  it.each(['FX_REFERENCE_PAIR', 'TREASURY_NOTE'])(
    'a %s is drawn as a reference line, never as candles',
    async (type) => {
      mockApi({
        ...BASE,
        [`GET /api/v1/instruments/${ID}`]: {
          status: 200,
          body: detail({ instrument_type: type, symbol: 'EUR/USD' }),
        },
      })
      renderApp(`/app/instrument/${ID}`)
      expect((await screen.findByTestId('reference-chart')).textContent).toBe(`EUR/USD|${type}`)
      expect(screen.queryByTestId('price-chart')).toBeNull()
    },
  )

  it('a market instrument still gets the candlestick chart', async () => {
    mockApi({ ...BASE, [`GET /api/v1/instruments/${ID}`]: { status: 200, body: detail() } })
    renderApp(`/app/instrument/${ID}`)
    expect(await screen.findByTestId('price-chart')).toBeTruthy()
    expect(screen.queryByTestId('reference-chart')).toBeNull()
  })
})
