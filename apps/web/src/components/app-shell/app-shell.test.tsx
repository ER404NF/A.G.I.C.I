import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearPreferences, loadPreferences } from '../../lib/ui-preferences'
import { setFixtureModeForTests } from '../../services/saved.service'
import { mockApi, SIGNED_IN, type MockResponder } from '../../test/mock-api'
import { renderApp } from '../../test/render-with-providers'
import { DESKTOP, MOBILE, setViewport, TABLET } from '../../test/viewport'

const CAPABILITIES: MockResponder = {
  status: 200,
  body: {
    capabilities: [
      {
        id: 'sec',
        display_name: 'SEC EDGAR',
        category: 'filings',
        status: 'available',
        mode: 'official',
        short_description: null,
        limitations: [],
      },
      {
        id: 'alpaca',
        display_name: 'Alpaca Market Data - IEX',
        category: 'market_data',
        status: 'limited',
        mode: 'licensed',
        short_description: null,
        limitations: ['IEX feed only, not consolidated'],
      },
      {
        id: 'ai',
        display_name: 'AI research',
        category: 'ai',
        status: 'blocked',
        mode: null,
        short_description: null,
        limitations: ['Not connected yet'],
      },
    ],
  },
}
const NO_NEWS: Record<string, MockResponder> = {
  'GET /api/v1/news': { status: 200, body: { items: [], next_cursor: null, as_of: null } },
  'GET /api/v1/news/sources': { status: 200, body: { sources: [] } },
}
const NOT_CONNECTED: MockResponder = { status: 200, body: { configured: false, model: null } }
const API = {
  ...SIGNED_IN,
  ...NO_NEWS,
  'GET /api/v1/meta/capabilities': CAPABILITIES,
  'GET /api/v1/ai/status': NOT_CONNECTED,
}

const launchers = () => document.querySelectorAll('[data-ai-launcher]')

beforeEach(() => {
  clearPreferences()
  setFixtureModeForTests('live')
  setViewport(DESKTOP)
})
afterEach(() => {
  vi.unstubAllGlobals()
  setFixtureModeForTests('live')
})

describe('landmarks and header order (M2.15, M2.16, M2.70)', () => {
  it('renders header, primary nav, main and a skip link in the right order', async () => {
    mockApi(API)
    renderApp('/app')
    await screen.findByRole('heading', { name: 'Search markets' })

    expect(screen.getByRole('banner')).toBeTruthy()
    expect(screen.getByRole('navigation', { name: 'Primary' })).toBeTruthy()
    const main = screen.getByRole('main')
    expect(main.id).toBe('main-content')
    expect(screen.getAllByRole('main')).toHaveLength(1)

    const tabbable = [
      'Skip to main content',
      /A\.G\.I\.C\.I\./, // product / home link
      'Global search',
      'News',
      'Show watchlists',
      'Open profile menu',
    ]
    const order = Array.from(document.querySelectorAll<HTMLElement>('a[href], button, input')).map(
      (el) =>
        el.getAttribute('aria-label') ??
        (el as HTMLInputElement).labels?.[0]?.textContent ??
        el.textContent ??
        el.id,
    )
    let cursor = -1
    for (const expected of tabbable) {
      const found = order.findIndex(
        (label, i) =>
          i > cursor &&
          (expected instanceof RegExp ? expected.test(label) : label.includes(expected)),
      )
      expect(found, `header item ${String(expected)} in order`).toBeGreaterThan(cursor)
      cursor = found
    }
  })

  it('skip link moves focus to the main region', async () => {
    mockApi(API)
    renderApp('/app')
    await screen.findByRole('heading', { name: 'Search markets' })
    await userEvent.setup().click(screen.getByText('Skip to main content'))
    expect(document.activeElement).toBe(screen.getByRole('main'))
  })

  it('sets the document title per page (M2.73)', async () => {
    mockApi(API)
    renderApp('/app')
    await waitFor(() => expect(document.title).toMatch(/^Workspace — /))
  })
})

describe('empty home (M2.21)', () => {
  it('shows dominant search, the AI launcher and the data-source strip — and no invented data', async () => {
    mockApi(API)
    renderApp('/app')
    expect(await screen.findByRole('heading', { name: 'Search markets' })).toBeTruthy()

    expect(screen.getByRole('combobox', { name: 'Search markets' })).toBeTruthy()
    expect(screen.getByText('Ask the research AI')).toBeTruthy()
    expect(await screen.findByText('SEC EDGAR')).toBeTruthy()
    expect(screen.getByText('Data & model sources')).toBeTruthy()
    // usable sources first; the AI entry is not a data-source badge
    expect(screen.queryByText('AI research')).toBeNull()
    expect(screen.getByRole('link', { name: 'View all data sources' })).toBeTruthy()

    // M2.55: nothing that looks like a market value or a partnership claim.
    const text = document.body.textContent ?? ''
    expect(text).not.toMatch(/\$\d|\d+\.\d+%|volume|RSI|prediction|P\/L/i)
    expect(text.toLowerCase()).not.toContain('partner')
  })

  it('a capability failure never blocks Home (M2.54)', async () => {
    mockApi({
      ...SIGNED_IN,
      'GET /api/v1/meta/capabilities': { status: 500, body: {} },
    })
    renderApp('/app')
    expect(await screen.findByText('Data-source status unavailable')).toBeTruthy()
    expect(screen.getByRole('combobox', { name: 'Search markets' })).toBeTruthy()
  })

  it('search shows real results from the local instrument master and opens one (M3.11.8)', async () => {
    const calls = mockApi({
      ...API,
      'GET /api/v1/instruments/search': {
        status: 200,
        body: {
          items: [
            {
              instrument_id: 'i-1',
              symbol: 'DUP',
              name: 'Dup NYSE',
              instrument_type: 'EQUITY_COMMON',
              primary_market: { mic: 'XNYS', country_code: 'US' },
              status: 'ACTIVE',
              provider_count: 0,
              test_instrument: false,
              match: { kind: 'SYMBOL_EXACT' },
            },
            {
              instrument_id: 'i-2',
              symbol: 'DUP',
              name: 'Dup Nasdaq',
              instrument_type: 'EQUITY_COMMON',
              primary_market: { mic: 'XNAS', country_code: 'US' },
              status: 'DELISTED',
              provider_count: 0,
              test_instrument: false,
              match: { kind: 'SYMBOL_EXACT' },
            },
          ],
          master_as_of: null,
          next_cursor: null,
        },
      },
    })
    const { router } = renderApp('/app')
    const user = userEvent.setup()
    const input = await screen.findByRole('combobox', {
      name: 'Search markets',
    })
    expect(input.getAttribute('placeholder')).toBe('Search currency pairs…')
    expect(input.getAttribute('aria-keyshortcuts')).toBe('Control+K Meta+K')
    await user.type(input, 'dup')

    // every market is listed with its label; an inactive listing says so
    const options = await screen.findAllByRole('option')
    expect(options).toHaveLength(2)
    expect(options[0]?.textContent).toContain('XNYS')
    expect(options[1]?.textContent).toContain('XNAS')
    expect(options[1]?.textContent).toContain('Delisted')
    expect(input.getAttribute('aria-expanded')).toBe('true')

    const searched = calls.filter((c) => c.path === '/api/v1/instruments/search')
    expect(new URL(searched[searched.length - 1]!.request.url).searchParams.get('q')).toBe('dup')

    await user.keyboard('{ArrowDown}{Enter}')
    await waitFor(() => expect(router.state.location.pathname).toBe('/app/instrument/i-2'))
    expect((input as HTMLInputElement).value).toBe('')
  })

  it('an empty result says so in terms of the enabled sources', async () => {
    mockApi({
      ...API,
      'GET /api/v1/instruments/search': {
        status: 200,
        body: { items: [], master_as_of: null, next_cursor: null },
      },
    })
    renderApp('/app')
    const user = userEvent.setup()
    await user.type(await screen.findByRole('combobox', { name: 'Search markets' }), 'zzzz')
    expect(
      (
        await screen.findAllByText(
          'No matching instruments in the currently enabled instrument sources.',
        )
      ).length,
    ).toBeGreaterThan(0)
  })

  it('a search failure is reported and never blocks the page', async () => {
    mockApi({
      ...API,
      'GET /api/v1/instruments/search': {
        status: 500,
        body: { error: { code: 'INTERNAL_ERROR' } },
      },
    })
    renderApp('/app')
    const user = userEvent.setup()
    await user.type(await screen.findByRole('combobox', { name: 'Search markets' }), 'aapl')
    expect(
      (await screen.findAllByText('Search is temporarily unavailable.')).length,
    ).toBeGreaterThan(0)
  })

  it('a superseded query can never overwrite the results of a newer one (M3 test 081)', async () => {
    const item = (id: string, symbol: string) => ({
      instrument_id: id,
      symbol,
      name: `${symbol} Inc.`,
      instrument_type: 'EQUITY_COMMON',
      primary_market: { mic: 'XNAS', country_code: 'US' },
      status: 'ACTIVE',
      provider_count: 0,
      test_instrument: false,
      match: { kind: 'SYMBOL_EXACT' },
    })
    const release: { first?: () => void } = {}
    const gate = new Promise<void>((resolve) => {
      release.first = resolve
    })
    // the SLOW response belongs to the FIRST query ("ab"); the newer query ("abc") answers at once
    const original = globalThis.fetch
    mockApi({
      ...API,
      'GET /api/v1/instruments/search': (request) => {
        const q = new URL(request.url).searchParams.get('q')
        return {
          status: 200,
          body: {
            items: [q === 'ab' ? item('stale', 'STALE') : item('fresh', 'FRESH')],
            master_as_of: null,
            next_cursor: null,
          },
        }
      },
    })
    const mocked = globalThis.fetch
    globalThis.fetch = (async (input: Request | string, init?: RequestInit) => {
      const request = typeof input === 'string' ? new Request(input) : input
      if (new URL(request.url).searchParams.get('q') === 'ab') await gate
      return mocked(input, init)
    }) as typeof fetch

    try {
      renderApp('/app')
      const user = userEvent.setup()
      const input = await screen.findByRole('combobox', { name: 'Search markets' })
      await user.type(input, 'ab')
      await waitFor(() => expect(release.first).toBeTruthy())
      await new Promise((resolve) => setTimeout(resolve, 300)) // debounce fires the slow "ab" request
      await user.type(input, 'c')
      expect(await screen.findByRole('option', { name: /FRESH/ })).toBeTruthy()
      release.first?.() // now the stale response finally arrives
      await new Promise((resolve) => setTimeout(resolve, 100))
      expect(screen.queryByRole('option', { name: /STALE/ })).toBeNull()
      expect(screen.getByRole('option', { name: /FRESH/ })).toBeTruthy()
    } finally {
      globalThis.fetch = original
    }
  })

  it('Escape closes the results list without leaving the page', async () => {
    mockApi({
      ...API,
      'GET /api/v1/instruments/search': {
        status: 200,
        body: {
          items: [
            {
              instrument_id: 'i-1',
              symbol: 'AAPL',
              name: 'Apple Inc.',
              instrument_type: 'EQUITY_COMMON',
              primary_market: { mic: 'XNAS', country_code: 'US' },
              status: 'ACTIVE',
              provider_count: 0,
              test_instrument: false,
              match: { kind: 'SYMBOL_EXACT' },
            },
          ],
          master_as_of: null,
          next_cursor: null,
        },
      },
    })
    const { router } = renderApp('/app')
    const user = userEvent.setup()
    const input = await screen.findByRole('combobox', {
      name: 'Search markets',
    })
    await user.type(input, 'aapl')
    await screen.findByRole('option')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('option')).toBeNull()
    expect(router.state.location.pathname).toBe('/app')
  })
})

describe('populated home (M2.22, M2.96)', () => {
  it('shows saved groups with identity metadata only', async () => {
    setFixtureModeForTests('populated')
    mockApi(API)
    renderApp('/app')
    expect(await screen.findByRole('heading', { name: 'Your workspace' })).toBeTruthy()

    const main = within(screen.getByRole('main'))
    expect(main.getByRole('heading', { name: 'US Market' })).toBeTruthy()
    expect(main.getByText('AAPL')).toBeTruthy()
    expect(main.getByText('Apple Inc.')).toBeTruthy()
    expect(main.getByRole('button', { name: 'Open Watchlists' })).toBeTruthy()
    expect(screen.getByRole('main').textContent).not.toMatch(/\$\d|\d+\.\d+%/)
  })
})

describe('docked sidebar (M2.27, M2.29)', () => {
  it('opens in place, is a plain aside (not a dialog) and does not change the route', async () => {
    mockApi(API)
    const { router } = renderApp('/app')
    const user = userEvent.setup()
    await screen.findByRole('heading', { name: 'Search markets' })
    expect(screen.queryByRole('complementary', { name: 'Watchlists' })).toBeNull()

    const toggle = screen.getByRole('button', { name: 'Show watchlists' })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    await user.click(toggle)

    const aside = await screen.findByRole('complementary', {
      name: 'Watchlists',
    })
    expect(aside.tagName).toBe('ASIDE')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(router.state.location.pathname).toBe('/app')
    expect(
      screen.getByRole('button', { name: 'Hide watchlists' }).getAttribute('aria-expanded'),
    ).toBe('true')

    await user.click(screen.getByRole('button', { name: 'Hide watchlists' }))
    await waitFor(() =>
      expect(screen.queryByRole('complementary', { name: 'Watchlists' })).toBeNull(),
    )
  })

  it('states truthfully that nothing is saved yet', async () => {
    mockApi(API)
    renderApp('/app')
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Show watchlists' }))
    const aside = await screen.findByRole('complementary', {
      name: 'Watchlists',
    })
    expect(within(aside).getByText(/No saved instruments yet/)).toBeTruthy()
  })

  it('lists fixture groups when populated, and survives route changes inside /app', async () => {
    setFixtureModeForTests('populated')
    mockApi(API)
    const { router } = renderApp('/app')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Show watchlists' }))
    const aside = await screen.findByRole('complementary', {
      name: 'Watchlists',
    })
    expect(within(aside).getByText('US Market')).toBeTruthy()

    await user.click(screen.getByRole('link', { name: 'News' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/app/news'))
    expect(screen.getByRole('complementary', { name: 'Watchlists' })).toBeTruthy() // state survived
  })

  it('remembers the desktop open state across a reload (M2.79) but a drawer never does', async () => {
    mockApi(API)
    const first = renderApp('/app')
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Show watchlists' }))
    await screen.findByRole('complementary', { name: 'Watchlists' })
    first.unmount()

    renderApp('/app') // "reload"
    expect(await screen.findByRole('complementary', { name: 'Watchlists' })).toBeTruthy()

    setViewport(TABLET)
    document.body.innerHTML = ''
    renderApp('/app')
    await screen.findByRole('heading', { name: 'Search markets' })
    expect(screen.queryByRole('dialog')).toBeNull() // drawer starts closed
  })
})

describe('AI launcher relocation (M2.31, M2.32, M2.68)', () => {
  it('exactly one launcher exists at all times and it moves home -> sidebar -> home', async () => {
    mockApi(API)
    renderApp('/app')
    const user = userEvent.setup()
    await screen.findByRole('heading', { name: 'Search markets' })

    expect(launchers()).toHaveLength(1)
    expect(
      within(screen.getByRole('main')).getByRole('button', {
        name: 'Ask the research AI',
      }),
    ).toBeTruthy()

    await user.click(screen.getByRole('button', { name: 'Show watchlists' }))
    const aside = await screen.findByRole('complementary', {
      name: 'Watchlists',
    })
    expect(launchers()).toHaveLength(1)
    expect(within(aside).getByRole('button', { name: 'AI Research' })).toBeTruthy()
    expect(
      within(screen.getByRole('main')).queryByRole('button', {
        name: 'Ask the research AI',
      }),
    ).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Hide watchlists' }))
    await waitFor(() => expect(launchers()).toHaveLength(1))
    expect(
      within(screen.getByRole('main')).getByRole('button', {
        name: 'Ask the research AI',
      }),
    ).toBeTruthy()
  })

  it('on other routes the launcher is floating; opening the sidebar moves it into the sidebar', async () => {
    mockApi(API)
    renderApp('/app/news')
    const user = userEvent.setup()
    await screen.findByRole('heading', { name: 'News', level: 1 })
    expect(launchers()).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Ask the research AI' }).className).toContain('fixed')

    await user.click(screen.getByRole('button', { name: 'Show watchlists' }))
    const aside = await screen.findByRole('complementary', {
      name: 'Watchlists',
    })
    expect(launchers()).toHaveLength(1)
    expect(within(aside).getByRole('button', { name: 'AI Research' })).toBeTruthy()
  })

  it('AI panel state survives the launcher relocating and is truthful', async () => {
    mockApi(API)
    renderApp('/app')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Ask the research AI' }))

    // docked beside the page on desktop: a complementary region, not a dialog (M10.48)
    const panel = await screen.findByRole('complementary', { name: 'AI Research' })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(await within(panel).findByText('AI research is not connected yet.')).toBeTruthy()
    expect(
      within(panel).getByText(/With your own NVIDIA key you can ask questions about your charts/),
    ).toBeTruthy()

    await user.keyboard('{Escape}')
    await waitFor(() =>
      expect(screen.queryByRole('complementary', { name: 'AI Research' })).toBeNull(),
    )
    await waitFor(() => expect(document.activeElement?.hasAttribute('data-ai-launcher')).toBe(true))
  })
})

describe('mobile drawer (M2.29, M2.49, M2.69)', () => {
  beforeEach(() => setViewport(MOBILE))

  it('uses a modal dialog with a title, close button, Escape and focus return', async () => {
    mockApi(API)
    renderApp('/app')
    const user = userEvent.setup()
    await screen.findByRole('heading', { name: 'Search markets' })
    expect(screen.queryByRole('complementary')).toBeNull()

    const toggle = screen.getByRole('button', { name: 'Show watchlists' })
    await user.click(toggle)
    const dialog = await screen.findByRole('dialog', { name: 'Watchlists' })
    expect(within(dialog).getByRole('button', { name: 'Close watchlists' })).toBeTruthy()

    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Show watchlists' })),
    )
  })

  it('opening AI from the drawer closes the drawer first — never two modals', async () => {
    mockApi(API)
    renderApp('/app')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Show watchlists' }))
    const drawer = await screen.findByRole('dialog', { name: 'Watchlists' })
    await user.click(within(drawer).getByRole('button', { name: 'AI Research' }))

    const ai = await screen.findByRole('dialog', { name: 'AI Research' })
    expect(ai).toBeTruthy()
    expect(screen.queryByRole('dialog', { name: 'Watchlists' })).toBeNull()
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
  })

  it('shows a compact search trigger that opens an expanded, focused search surface (M2.75)', async () => {
    mockApi(API)
    renderApp('/app')
    const user = userEvent.setup()
    await screen.findByRole('heading', { name: 'Search markets' })
    expect(screen.queryByRole('combobox', { name: 'Global search' })).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Search' }))
    const dialog = await screen.findByRole('dialog', {
      name: 'Search markets',
    })
    await waitFor(() => expect(document.activeElement?.id).toBe('compact-search'))
    expect(within(dialog).getByRole('combobox')).toBeTruthy()

    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })
})

describe('search shortcut (M2.19)', () => {
  it('Ctrl+K focuses the header search on desktop', async () => {
    mockApi(API)
    renderApp('/app')
    await screen.findByRole('heading', { name: 'Search markets' })
    await userEvent.setup().keyboard('{Control>}k{/Control}')
    expect(document.activeElement?.id).toBe('global-search')
  })

  it('a bare "/" does nothing (no global character shortcut)', async () => {
    mockApi(API)
    renderApp('/app')
    await screen.findByRole('heading', { name: 'Search markets' })
    await userEvent.setup().keyboard('/')
    expect(document.activeElement?.id).not.toBe('global-search')
  })
})

describe('profile menu (M2.35)', () => {
  it('lists the account, Settings, Data sources and Sign out — and nothing trading-related', async () => {
    mockApi(API)
    renderApp('/app')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Open profile menu' }))

    expect(await screen.findByText('owner@example.com')).toBeTruthy()
    const items = screen.getAllByRole('menuitem').map((el) => el.textContent)
    expect(items).toEqual(['Settings', 'Data sources', 'Sign out'])
  })

  it('Settings navigates to /app/settings', async () => {
    mockApi(API)
    const { router } = renderApp('/app')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Open profile menu' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Settings' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/app/settings'))
    expect(await screen.findByRole('navigation', { name: 'Settings' })).toBeTruthy()
  })
})

describe('other routes', () => {
  it('News is truthful: with nothing collected it says so and never shows a headline (M2.34)', async () => {
    mockApi(API)
    renderApp('/app/news')
    expect(await screen.findByText('No news source is switched on')).toBeTruthy()
    expect(screen.queryByRole('list', { name: 'News, newest first' })).toBeNull()
    expect(document.title).toMatch(/^News — /)
  })

  it('Settings uses links with aria-current, not ARIA tabs (M2.71)', async () => {
    mockApi(API)
    renderApp('/app/settings/appearance')
    const nav = await screen.findByRole('navigation', { name: 'Settings' })
    expect(within(nav).getByRole('link', { name: 'Appearance' }).getAttribute('aria-current')).toBe(
      'page',
    )
    expect(
      within(nav).getByRole('link', { name: 'Overview' }).getAttribute('aria-current'),
    ).toBeNull()
    expect(screen.queryByRole('tablist')).toBeNull()
  })

  it('Appearance changes the theme and density immediately and persists them', async () => {
    mockApi(API)
    renderApp('/app/settings/appearance')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('radio', { name: 'Light' }))
    expect(document.documentElement.getAttribute('data-theme')).toBe('light')
    await user.click(screen.getByRole('radio', { name: 'Compact' }))
    expect(document.documentElement.getAttribute('data-density')).toBe('compact')
    expect(loadPreferences()).toMatchObject({
      theme: 'light',
      density: 'compact',
    })
  })

  it('Data Sources is read-only, spells out every status and shows limitations', async () => {
    mockApi(API)
    renderApp('/app/settings/data-sources')
    expect(await screen.findByRole('heading', { name: 'Data sources', level: 1 })).toBeTruthy()
    expect(await screen.findByText('Alpaca Market Data - IEX')).toBeTruthy()
    expect(screen.getByText('IEX feed only, not consolidated')).toBeTruthy()
    for (const meaning of [
      'Source can be used without additional user configuration.',
      'Required credentials/configuration are present.',
      'Source works but has known free-tier/coverage constraints.',
    ]) {
      expect(screen.getByText(meaning)).toBeTruthy()
    }
    // "Connected" is never used as a status label (M2.37).
    expect(screen.queryByText('Connected', { exact: true })).toBeNull()
  })

  it('Data Sources shows instrument-master source health and its last problem', async () => {
    mockApi({
      ...API,
      'GET /api/v1/instrument-master/sources': {
        status: 200,
        body: {
          sources: [
            {
              source_id: 'nasdaq_listed',
              mode: 'automatic',
              health: 'FAILED',
              last_success_at: '2026-09-20T08:00:00Z',
              last_checked_at: '2026-09-21T08:00:00Z',
              consecutive_failures: 2,
              last_error: 'HTTP 503',
              record_count: 5000,
              content_sha256: 'a'.repeat(64),
              parser_version: '1',
              asset_scope: 'U.S. Nasdaq-listed securities',
              refresh_cadence: 'daily',
              rights_note: 'Public reference-data file.',
              last_verified: 'not verified',
            },
            {
              source_id: 'iso_mic',
              mode: 'automatic',
              health: 'NEVER_SYNCED',
              last_success_at: null,
              last_checked_at: null,
              consecutive_failures: 0,
              last_error: null,
              record_count: null,
              content_sha256: null,
              parser_version: null,
              asset_scope: null,
              refresh_cadence: 'monthly',
              rights_note: null,
              last_verified: null,
            },
          ],
        },
      },
    })
    renderApp('/app/settings/data-sources')
    const list = await screen.findByRole('list', { name: 'Instrument list sources' })
    expect(within(list).getByText('Last refresh failed')).toBeTruthy()
    expect(within(list).getByText('Never refreshed')).toBeTruthy()
    expect(within(list).getByText('Last problem: HTTP 503')).toBeTruthy()
    expect(within(list).getByText('5000')).toBeTruthy()
    expect(within(list).getByText(/has not been tried with real data yet/)).toBeTruthy()
  })
})
