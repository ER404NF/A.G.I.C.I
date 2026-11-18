import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { clearPreferences } from '../../lib/ui-preferences'
import { setFixtureModeForTests } from '../../services/saved.service'
import { mockApi, SIGNED_IN, type ApiCall, type MockResponder } from '../../test/mock-api'
import { renderApp } from '../../test/render-with-providers'
import { DESKTOP, setViewport } from '../../test/viewport'

const summary = (id: string, name: string, count: number, version = 3) => ({
  watchlist_id: id,
  name,
  position: 1024,
  version,
  item_count: count,
  created_at: '2026-09-21T09:00:00Z',
  updated_at: '2026-09-21T09:00:00Z',
})
const item = (id: string, symbol: string) => ({
  watchlist_item_id: `wi-${id}`,
  instrument_id: id,
  position: 1024,
  note: null,
  added_at: '2026-09-21T09:00:00Z',
  symbol,
  name: `${symbol} Inc.`,
  instrument_type: 'EQUITY_COMMON',
  market_mic: 'XNAS',
  lifecycle_status: symbol === 'OLD' ? 'DELISTED' : 'ACTIVE',
})

function routes(extra: Record<string, MockResponder> = {}): Record<string, MockResponder> {
  return {
    ...SIGNED_IN,
    'GET /api/v1/meta/capabilities': { status: 200, body: { capabilities: [] } },
    'GET /api/v1/watchlists': {
      status: 200,
      body: { watchlists: [summary('w1', 'US Market', 3), summary('w2', 'Forex', 0)] },
    },
    'GET /api/v1/watchlists/w1': {
      status: 200,
      body: {
        ...summary('w1', 'US Market', 3),
        items: [item('a', 'AAPL'), item('b', 'MSFT'), item('c', 'OLD')],
      },
    },
    'GET /api/v1/watchlists/w2': { status: 200, body: { ...summary('w2', 'Forex', 0), items: [] } },
    'GET /api/v1/watchlists/archived': { status: 200, body: { watchlists: [] } },
    ...extra,
  }
}

const bodyOf = (calls: ApiCall[], method: string, path: string) =>
  calls
    .find((c) => c.method === method && c.path === path)!
    .request.clone()
    .json()

beforeEach(() => {
  clearPreferences()
  setFixtureModeForTests('live')
  setViewport(DESKTOP)
})
afterEach(() => {
  Reflect.deleteProperty(URL, 'createObjectURL')
  Reflect.deleteProperty(URL, 'revokeObjectURL')
})

describe('watchlists page (M3.12)', () => {
  it('lists every watchlist with its items, states lifecycle, and links to instruments', async () => {
    mockApi(routes())
    renderApp('/app/watchlists')
    expect(await screen.findByRole('heading', { name: 'Watchlists', level: 1 })).toBeTruthy()
    const us = within(await screen.findByRole('region', { name: 'US Market' }))
    expect(us.getByText('3 instruments')).toBeTruthy()
    expect(us.getByRole('link', { name: /AAPL/ }).getAttribute('href')).toBe('/app/instrument/a')
    expect(us.getByText(/delisted/)).toBeTruthy()
    const forex = within(screen.getByRole('region', { name: 'Forex' }))
    expect(forex.getByText(/Nothing saved here yet/)).toBeTruthy()
    expect(document.title).toMatch(/^Watchlists — /)
  })

  it('renames with the version it rendered from', async () => {
    const calls = mockApi(
      routes({
        'PATCH /api/v1/watchlists/w1': { status: 200, body: summary('w1', 'US Stocks', 3, 4) },
      }),
    )
    renderApp('/app/watchlists')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Rename US Market' }))
    const input = screen.getByLabelText('Rename US Market')
    await user.clear(input)
    await user.type(input, 'US Stocks')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    expect(await bodyOf(calls, 'PATCH', '/api/v1/watchlists/w1')).toEqual({
      name: 'US Stocks',
      expected_version: 3,
    })
  })

  it('a stale rename says the list changed elsewhere and does not pretend it saved', async () => {
    mockApi(
      routes({
        'PATCH /api/v1/watchlists/w1': {
          status: 409,
          body: {
            error: {
              code: 'WATCHLIST_VERSION_CONFLICT',
              message: 'x',
              details: { current_version: 9 },
            },
          },
        },
      }),
    )
    renderApp('/app/watchlists')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Rename US Market' }))
    await user.type(screen.getByLabelText('Rename US Market'), '2')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText(/changed elsewhere/)).toBeTruthy()
  })

  it('reorders lists and items by sending the full new order', async () => {
    const calls = mockApi(
      routes({
        'POST /api/v1/watchlists/reorder': { status: 200, body: { watchlists: [] } },
        'POST /api/v1/watchlists/w1/items/reorder': {
          status: 200,
          body: { ...summary('w1', 'US Market', 3, 4), items: [] },
        },
      }),
    )
    renderApp('/app/watchlists')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Move Forex up' }))
    await waitFor(() =>
      expect(calls.some((c) => c.path === '/api/v1/watchlists/reorder')).toBe(true),
    )
    expect(await bodyOf(calls, 'POST', '/api/v1/watchlists/reorder')).toEqual({
      watchlist_ids: ['w2', 'w1'],
    })

    await user.click(screen.getByRole('button', { name: 'Move MSFT up in US Market' }))
    await waitFor(() =>
      expect(calls.some((c) => c.path === '/api/v1/watchlists/w1/items/reorder')).toBe(true),
    )
    expect(await bodyOf(calls, 'POST', '/api/v1/watchlists/w1/items/reorder')).toEqual({
      instrument_ids: ['b', 'a', 'c'],
      expected_version: 3,
    })
    // edges cannot move further
    expect(
      (screen.getByRole('button', { name: 'Move US Market up' }) as HTMLButtonElement).disabled,
    ).toBe(true)
    expect(
      (screen.getByRole('button', { name: 'Move AAPL up in US Market' }) as HTMLButtonElement)
        .disabled,
    ).toBe(true)
    expect(
      (screen.getByRole('button', { name: 'Move OLD down in US Market' }) as HTMLButtonElement)
        .disabled,
    ).toBe(true)
  })

  it('removes an item and archives a list only after confirmation', async () => {
    const calls = mockApi(
      routes({
        'DELETE /api/v1/watchlists/w1/items/a': { status: 204 },
        'DELETE /api/v1/watchlists/w2': { status: 204 },
      }),
    )
    renderApp('/app/watchlists')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Remove AAPL from US Market' }))
    await waitFor(() =>
      expect(calls.some((c) => c.path === '/api/v1/watchlists/w1/items/a')).toBe(true),
    )

    await user.click(screen.getByRole('button', { name: 'Archive Forex' }))
    const dialog = await screen.findByRole('dialog', { name: 'Archive Forex?' })
    expect(within(dialog).getByText(/hidden, not deleted/)).toBeTruthy()
    expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/v1/watchlists/w2')).toBe(
      false,
    )
    await user.click(within(dialog).getByRole('button', { name: 'Archive' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/v1/watchlists/w2')).toBe(
        true,
      ),
    )
  })

  it('creates a watchlist', async () => {
    const calls = mockApi(
      routes({
        'POST /api/v1/watchlists': { status: 201, body: summary('w3', 'Turkish Market', 0, 1) },
      }),
    )
    renderApp('/app/watchlists')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('New watchlist'), 'Turkish Market')
    await user.click(screen.getByRole('button', { name: 'Create watchlist' }))
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/watchlists')).toBe(true),
    )
    expect(await bodyOf(calls, 'POST', '/api/v1/watchlists')).toEqual({ name: 'Turkish Market' })
  })

  it('shows an empty state and an error state', async () => {
    mockApi(routes({ 'GET /api/v1/watchlists': { status: 200, body: { watchlists: [] } } }))
    const first = renderApp('/app/watchlists')
    expect(await screen.findByText('No watchlists yet')).toBeTruthy()
    first.unmount()

    mockApi(
      routes({
        'GET /api/v1/watchlists': { status: 500, body: { error: { code: 'INTERNAL_ERROR' } } },
      }),
    )
    renderApp('/app/watchlists')
    expect(await screen.findByText('Watchlists are unavailable')).toBeTruthy()
  })
})

describe('import and export (M3.12.9)', () => {
  const report = (dryRun: boolean) => ({
    dry_run: dryRun,
    totals: { would_create: 1, would_add: 2, already_present: 1, ambiguous: 1, unresolved: 1 },
    watchlists: [
      {
        name: 'Imported',
        would_create: true,
        would_add: [
          { row: 1, symbol: 'AAPL' },
          { row: 2, symbol: 'MSFT' },
        ],
        already_present: [{ row: 3, symbol: 'IBM' }],
        ambiguous: [{ row: 4, symbol: 'DUP', reason: 'symbol without a market_mic is not enough' }],
        unresolved: [{ row: 5, symbol: 'NOPE', reason: 'no identifier matched' }],
        error: null,
      },
    ],
  })

  it('checks a file first, lists every unmatched row, and only then imports', async () => {
    const calls = mockApi(
      routes({
        'POST /api/v1/watchlists/import': (request) => ({
          status: 200,
          body: report(new URL(request.url).searchParams.get('dry_run') === 'true'),
        }),
      }),
    )
    renderApp('/app/watchlists')
    const user = userEvent.setup()
    const file = new File(['watchlist_name,symbol\nImported,AAPL\n'], 'lists.csv', {
      type: 'text/csv',
    })
    await user.upload(await screen.findByLabelText(/Import a watchlist file/), file)
    const importButton = screen.getByRole('button', {
      name: /^Import \d+ instruments$/,
    }) as HTMLButtonElement
    expect(importButton.disabled).toBe(true) // nothing has been checked yet

    await user.click(screen.getByRole('button', { name: 'Check file' }))
    expect(await screen.findByText(/Check result \(nothing has been changed\)/)).toBeTruthy()
    const check = calls.find((c) => c.path === '/api/v1/watchlists/import')!
    expect(new URL(check.request.url).searchParams.get('dry_run')).toBe('true')
    expect(check.request.headers.get('content-type')).toBe('text/csv')
    expect(await check.request.clone().text()).toContain('Imported,AAPL')

    // unmatched rows are shown, with the reason, never dropped
    expect(screen.getByText('Ambiguous (1)')).toBeTruthy()
    expect(screen.getByText('Not found (1)')).toBeTruthy()
    expect(screen.getByText(/never guessed from a company name/)).toBeTruthy()
    expect(document.body.textContent).toContain('1 new list · 2 to add · 1 already present')

    const apply = screen.getByRole('button', { name: 'Import 2 instruments' })
    expect((apply as HTMLButtonElement).disabled).toBe(false)
    await user.click(apply)
    expect(await screen.findByText('Import finished')).toBeTruthy()
    const applied = calls.filter((c) => c.path === '/api/v1/watchlists/import')
    expect(new URL(applied[applied.length - 1]!.request.url).searchParams.get('dry_run')).toBe(
      'false',
    )
  })

  it('a JSON file is sent as JSON, and a bad file is reported', async () => {
    const calls = mockApi(
      routes({
        'POST /api/v1/watchlists/import': {
          status: 422,
          body: { error: { code: 'VALIDATION_ERROR', message: 'the upload is not valid JSON' } },
        },
      }),
    )
    renderApp('/app/watchlists')
    const user = userEvent.setup()
    await user.upload(
      await screen.findByLabelText(/Import a watchlist file/),
      new File(['not json'], 'lists.json', { type: 'application/json' }),
    )
    await user.click(screen.getByRole('button', { name: 'Check file' }))
    expect(await screen.findByText('the upload is not valid JSON')).toBeTruthy()
    const call = calls.find((c) => c.path === '/api/v1/watchlists/import')!
    expect(call.request.headers.get('content-type')).toBe('application/json')
  })

  it('exports JSON and CSV as downloads', async () => {
    const created: Blob[] = []
    // jsdom has no object-URL support: define just the two statics (a stubbed global URL
    // would break `new URL(...)` used by the mock server).
    Object.defineProperty(URL, 'createObjectURL', {
      configurable: true,
      value: (blob: Blob) => {
        created.push(blob)
        return 'blob:test'
      },
    })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: () => undefined })
    const calls = mockApi(
      routes({
        'GET /api/v1/watchlists/export': (request) =>
          new URL(request.url).searchParams.get('format') === 'csv'
            ? { status: 200, body: 'watchlist_name\n' }
            : { status: 200, body: { schema_version: 1, watchlists: [] } },
      }),
    )
    renderApp('/app/watchlists')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /Export JSON/ }))
    await waitFor(() => expect(created).toHaveLength(1))
    await user.click(screen.getByRole('button', { name: /Export CSV/ }))
    await waitFor(() => expect(created).toHaveLength(2))
    const formats = calls
      .filter((c) => c.path === '/api/v1/watchlists/export')
      .map((c) => new URL(c.request.url).searchParams.get('format'))
    expect(formats).toEqual(['json', 'csv'])
  })
})

describe('entry points', () => {
  it('the sidebar links to the management page', async () => {
    mockApi(routes())
    renderApp('/app')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Show watchlists' }))
    const manage = await screen.findByRole('link', { name: 'Manage' })
    expect(manage.getAttribute('href')).toBe('/app/watchlists')
  })
})

describe('archived watchlists (M3.12.6)', () => {
  it('lists archived lists and restores one', async () => {
    const calls = mockApi(
      routes({
        'GET /api/v1/watchlists/archived': {
          status: 200,
          body: { watchlists: [summary('w9', 'Old idea', 4)] },
        },
        'POST /api/v1/watchlists/w9/restore': {
          status: 200,
          body: summary('w9', 'Old idea', 4, 5),
        },
      }),
    )
    renderApp('/app/watchlists')
    const user = userEvent.setup()
    const section = within(await screen.findByRole('region', { name: 'Archived watchlists' }))
    expect(section.getByText('Old idea')).toBeTruthy()
    expect(section.getByText('4 instruments')).toBeTruthy()
    await user.click(section.getByRole('button', { name: 'Restore Old idea' }))
    await waitFor(() =>
      expect(
        calls.some((c) => c.method === 'POST' && c.path === '/api/v1/watchlists/w9/restore'),
      ).toBe(true),
    )
  })

  it('a restore that hits a taken name is reported and nothing pretends it worked', async () => {
    mockApi(
      routes({
        'GET /api/v1/watchlists/archived': {
          status: 200,
          body: { watchlists: [summary('w9', 'Forex', 0)] },
        },
        'POST /api/v1/watchlists/w9/restore': {
          status: 409,
          body: { error: { code: 'CONFLICT', message: 'x' } },
        },
      }),
    )
    renderApp('/app/watchlists')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Restore Forex' }))
    expect(await screen.findByText('You already have a watchlist with that name.')).toBeTruthy()
  })

  it('shows no archived section when nothing is archived', async () => {
    mockApi(routes())
    renderApp('/app/watchlists')
    await screen.findByRole('heading', { name: 'Watchlists', level: 1 })
    expect(screen.queryByRole('region', { name: 'Archived watchlists' })).toBeNull()
  })
})

describe('sidebar states (M3 test 113)', () => {
  it('"nothing saved" and "watchlists unavailable" are different, honest states', async () => {
    mockApi(routes({ 'GET /api/v1/watchlists': { status: 200, body: { watchlists: [] } } }))
    const first = renderApp('/app')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Show watchlists' }))
    const aside = await screen.findByRole('complementary', { name: 'Watchlists' })
    expect(await within(aside).findByText(/No saved instruments yet/)).toBeTruthy()
    expect(within(aside).queryByText(/temporarily unavailable/)).toBeNull()
    first.unmount()

    mockApi(
      routes({
        'GET /api/v1/watchlists': { status: 500, body: { error: { code: 'INTERNAL_ERROR' } } },
      }),
    )
    renderApp('/app')
    // the sidebar preference from the first render persists (it is open already)
    const toggle = await screen.findByRole('button', { name: /watchlists/i })
    if (toggle.getAttribute('aria-expanded') !== 'true') await user.click(toggle)
    const broken = await screen.findByRole('complementary', { name: 'Watchlists' })
    expect(await within(broken).findByText(/temporarily unavailable/)).toBeTruthy()
    expect(within(broken).queryByText(/No saved instruments yet/)).toBeNull()
  })
})
