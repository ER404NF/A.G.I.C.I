import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { describe, expect, it } from 'vitest'
import { createAppQueryClient } from '../../../app/create-app'
import { NewsPage } from '../../../pages/news/news-page'
import {
  EMPTY_FILTERS,
  hasFilters,
  hasMoreFilters,
  newsQuery,
  utcInstant,
} from '../../../services/news.service'
import { mockApi, type ApiCall } from '../../../test/mock-api'

const ITEM = {
  news_id: 'n1',
  source_id: 'fed_press',
  source_name: 'Federal Reserve press releases',
  authority_class: 'PRIMARY_CENTRAL_BANK',
  is_official: true,
  title: 'Federal Reserve Board announces enforcement action against Acme Robotics Inc.',
  summary: null,
  language: 'en',
  canonical_url: null,
  published_at: null,
  published_at_original: null,
  published_at_confidence: null,
  source_updated_at: null,
  first_observed_at: '2026-10-18T18:00:40Z',
  last_observed_at: '2026-10-18T18:10:40Z',
  availability: 'LIVE',
  status: 'ACTIVE',
  current_revision: 1,
  flags: [],
  event_type: 'LEGAL_REGULATORY',
  entities: [
    {
      entity_type: 'ISSUER',
      name: 'Acme Robotics Inc.',
      issuer_id: 'iss-1',
      instrument_id: null,
      method: 'ALIAS_REGISTRY',
    },
    {
      entity_type: 'INSTRUMENT',
      name: 'ACME Acme Robotics Inc.',
      issuer_id: null,
      instrument_id: 'i-acme',
      method: 'CANONICAL_REGISTRY',
    },
  ],
}

const ROUTES = {
  'GET /api/v1/news': { status: 200, body: { items: [ITEM], next_cursor: null, as_of: null } },
  'GET /api/v1/news/sources': { status: 200, body: { sources: [] } },
  'GET /api/v1/watchlists': {
    status: 200,
    body: {
      watchlists: [
        { watchlist_id: 'w1', name: 'Tech', item_count: 2, version: 1, sort_order: 1 },
        { watchlist_id: 'w2', name: 'Energy', item_count: 0, version: 1, sort_order: 2 },
      ],
    },
  },
  'GET /api/v1/venues': {
    status: 200,
    body: {
      venues: [
        {
          mic: 'XNYS',
          name: 'New York Stock Exchange',
          country_code: 'US',
          lifecycle_status: 'ACTIVE',
        },
        { mic: 'XIST', name: 'Borsa Istanbul', country_code: 'TR', lifecycle_status: 'ACTIVE' },
        { mic: 'XNAS', name: 'Nasdaq', country_code: 'US', lifecycle_status: 'ACTIVE' },
        { mic: null, name: 'A synthetic venue', country_code: null, lifecycle_status: 'ACTIVE' },
      ],
    },
  },
  'GET /api/v1/instruments/search': {
    status: 200,
    body: {
      items: [
        {
          instrument_id: 'i-acme',
          symbol: 'ACME',
          name: 'Acme Robotics Inc.',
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
}

function Where() {
  return <p data-testid="where">{useLocation().pathname}</p>
}

function renderPage() {
  return render(
    <MemoryRouter>
      <QueryClientProvider client={createAppQueryClient()}>
        <NewsPage />
        <Where />
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

function lastFeedQuery(calls: ApiCall[]): URLSearchParams {
  const feed = calls.filter((c) => c.path === '/api/v1/news')
  return new URL(feed[feed.length - 1]!.request.url).searchParams
}

async function openMore(user: ReturnType<typeof userEvent.setup>) {
  await screen.findAllByRole('listitem')
  await user.click(screen.getByRole('button', { name: 'More filters' }))
}

describe('the filters behind "More filters"', () => {
  it('are hidden until asked for, and the panel says what they match', async () => {
    const user = userEvent.setup()
    const calls = mockApi(ROUTES)
    renderPage()
    await screen.findAllByRole('listitem')
    const toggle = screen.getByRole('button', { name: 'More filters' })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByLabelText('Type of event')).toBeNull()
    expect(calls.some((c) => c.path === '/api/v1/venues')).toBe(false) // nothing asked yet
    await user.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    for (const label of [
      'Watchlist',
      'Type of event',
      'Language',
      'Market',
      'Country',
      'First seen from (UTC)',
      'First seen until (UTC)',
    ]) {
      expect(screen.getByLabelText(label)).toBeTruthy()
    }
    expect(screen.getByRole('combobox', { name: 'Filter by instrument' })).toBeTruthy()
    expect(screen.getByText(/a headline that is not an event is not in those views/)).toBeTruthy()
    expect(screen.queryByText(/portfolio/i)).toBeNull() // no portfolio exists to filter by
  })

  it('can be closed again while none is set, and the toggle says which way it is', async () => {
    const user = userEvent.setup()
    mockApi(ROUTES)
    renderPage()
    await openMore(user)
    const toggle = screen.getByRole('button', { name: 'More filters' })
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    await user.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByLabelText('Type of event')).toBeNull()
  })

  it('go back to "Any" and are then no filter at all', async () => {
    const user = userEvent.setup()
    mockApi(ROUTES)
    renderPage()
    await openMore(user)
    await waitFor(() =>
      expect(within(screen.getByLabelText('Market')).getAllByRole('option')).toHaveLength(4),
    )
    for (const [label, value] of [
      ['Watchlist', 'w1'],
      ['Type of event', 'EARNINGS'],
      ['Market', 'XNAS'],
      ['Country', 'US'],
    ] as const) {
      await user.selectOptions(screen.getByLabelText(label), value)
      expect(screen.getByRole('button', { name: 'Clear filters' })).toBeTruthy()
      await user.selectOptions(screen.getByLabelText(label), 'Any')
      expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull()
      expect(screen.getByRole('button', { name: 'More filters' }).hasAttribute('disabled')).toBe(
        false,
      )
    }
  })

  it('keep the window the right way round, and suggest a few languages', async () => {
    const user = userEvent.setup()
    mockApi(ROUTES)
    renderPage()
    await openMore(user)
    const from = screen.getByLabelText('First seen from (UTC)')
    const until = screen.getByLabelText('First seen until (UTC)')
    expect(from.getAttribute('max')).toBeNull()
    expect(until.getAttribute('min')).toBeNull()
    await user.type(from, '2026-10-18T08:30')
    await user.type(until, '2026-10-19T09:45')
    expect(until.getAttribute('min')).toBe('2026-10-18T08:30')
    expect(from.getAttribute('max')).toBe('2026-10-19T09:45')
    const language = screen.getByLabelText('Language')
    const suggestions = Array.from(
      document.querySelectorAll(`datalist[id="${language.getAttribute('list')}"] option`),
    ).map((option) => option.getAttribute('value'))
    expect(suggestions).toEqual(['en', 'tr', 'de', 'fr', 'es'])
  })

  it('offer the user’s watchlists, the markets that have a code and each country once', async () => {
    const user = userEvent.setup()
    mockApi(ROUTES)
    renderPage()
    await openMore(user)
    const lists = await screen.findByRole('option', { name: 'Tech' })
    expect(lists).toBeTruthy()
    expect(
      within(screen.getByLabelText('Watchlist'))
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Any', 'Tech', 'Energy'])
    await waitFor(() =>
      expect(within(screen.getByLabelText('Market')).getAllByRole('option')).toHaveLength(4),
    )
    expect(
      within(screen.getByLabelText('Market'))
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Any', 'XIST · Borsa Istanbul', 'XNAS · Nasdaq', 'XNYS · New York Stock Exchange'])
    expect(
      within(screen.getByLabelText('Country'))
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Any', 'TR', 'US'])
    expect(
      within(screen.getByLabelText('Type of event')).getAllByRole('option').length,
    ).toBeGreaterThan(20)
  })

  it('send the choice with the request, one at a time and all together', async () => {
    const user = userEvent.setup()
    const calls = mockApi(ROUTES)
    renderPage()
    await openMore(user)

    await user.selectOptions(await screen.findByLabelText('Watchlist'), 'w1')
    await waitFor(() => expect(lastFeedQuery(calls).get('watchlist_id')).toBe('w1'))
    await user.selectOptions(screen.getByLabelText('Type of event'), 'LEGAL_REGULATORY')
    await waitFor(() => expect(lastFeedQuery(calls).get('event_type')).toBe('LEGAL_REGULATORY'))
    await waitFor(() =>
      expect(within(screen.getByLabelText('Market')).getAllByRole('option')).toHaveLength(4),
    )
    await user.selectOptions(screen.getByLabelText('Market'), 'XNAS')
    await user.selectOptions(screen.getByLabelText('Country'), 'US')
    await user.type(screen.getByLabelText('Language'), 'en')
    await user.type(screen.getByLabelText('First seen from (UTC)'), '2026-10-18T08:30')
    await user.type(screen.getByLabelText('First seen until (UTC)'), '2026-10-19T09:45')

    await waitFor(() => {
      const sent: Record<string, string> = {}
      lastFeedQuery(calls).forEach((value, key) => {
        sent[key] = value
      })
      expect(sent).toMatchObject({
        watchlist_id: 'w1',
        event_type: 'LEGAL_REGULATORY',
        market: 'XNAS',
        country: 'US',
        language: 'en',
        observed_from: '2026-10-18T08:30:00Z',
        observed_to: '2026-10-19T09:45:00Z',
      })
    })
    expect(lastFeedQuery(calls).has('instrument_id')).toBe(false)
  })

  it('pick an instrument from the search, show it as a filter and let it be removed', async () => {
    const user = userEvent.setup()
    const calls = mockApi(ROUTES)
    renderPage()
    await openMore(user)
    const input = screen.getByRole('combobox', { name: 'Filter by instrument' })
    expect(input.getAttribute('aria-keyshortcuts')).toBeNull() // not the header's Ctrl+K field
    expect(input.getAttribute('placeholder')).toBe('Symbol or name')
    await user.type(input, 'acme')
    await user.click(await screen.findByRole('option', { name: /ACME/ }))
    expect(screen.getByTestId('where').textContent).toBe('/') // chosen for the filter, not opened
    await waitFor(() => expect(lastFeedQuery(calls).get('instrument_id')).toBe('i-acme'))
    expect(screen.getByText('ACME · Acme Robotics Inc.')).toBeTruthy()
    expect(screen.queryByRole('combobox', { name: 'Filter by instrument' })).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Remove the instrument filter' }))
    // the unfiltered feed was loaded before, so it is shown again without a new request
    expect(await screen.findByRole('combobox', { name: 'Filter by instrument' })).toBeTruthy()
    expect(screen.queryByText('ACME · Acme Robotics Inc.')).toBeNull()
    expect(screen.getByRole('button', { name: 'More filters' }).hasAttribute('disabled')).toBe(
      false,
    )
  })

  it('stay open while any of them is set, and "Clear filters" resets them all and closes it', async () => {
    const user = userEvent.setup()
    const calls = mockApi(ROUTES)
    renderPage()
    await openMore(user)
    await user.selectOptions(await screen.findByLabelText('Type of event'), 'EARNINGS')
    const toggle = screen.getByRole('button', { name: 'More filters' })
    await waitFor(() => expect(toggle.hasAttribute('disabled')).toBe(true))
    await user.click(screen.getByRole('button', { name: 'Clear filters' }))
    // back to the unfiltered feed (already loaded, so no new request), and the panel is closed
    expect(await screen.findAllByRole('listitem')).toHaveLength(1)
    expect(screen.queryByLabelText('Type of event')).toBeNull()
    expect(lastFeedQuery(calls).get('event_type')).toBe('EARNINGS') // the last request made
    expect(screen.getByRole('button', { name: 'More filters' }).hasAttribute('disabled')).toBe(
      false,
    )
    expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull()
  })

  it('say nothing matches, not that nothing was collected, when they leave nothing', async () => {
    const user = userEvent.setup()
    mockApi({
      ...ROUTES,
      'GET /api/v1/news': (request) => {
        const wanted = new URL(request.url).searchParams.get('event_type')
        return {
          status: 200,
          body: { items: wanted ? [] : [ITEM], next_cursor: null, as_of: null },
        }
      },
    })
    renderPage()
    await openMore(user)
    await user.selectOptions(await screen.findByLabelText('Type of event'), 'EARNINGS')
    expect(await screen.findByText('Nothing matches these filters')).toBeTruthy()
  })

  it('keep working when the watchlists or the markets cannot be loaded', async () => {
    const user = userEvent.setup()
    mockApi({
      ...ROUTES,
      'GET /api/v1/watchlists': { status: 500, body: {} },
      'GET /api/v1/venues': { status: 500, body: {} },
    })
    renderPage()
    await openMore(user)
    expect(await screen.findByLabelText('Type of event')).toBeTruthy()
    expect(within(screen.getByLabelText('Market')).getAllByRole('option')).toHaveLength(1)
    expect(within(screen.getByLabelText('Watchlist')).getAllByRole('option')).toHaveLength(1)
    expect(screen.getAllByRole('listitem').length).toBeGreaterThan(0) // the feed itself is unaffected
  })
})

describe('the card', () => {
  it('names what the event is about, linking the instrument and not the company', async () => {
    mockApi(ROUTES)
    renderPage()
    const card = (await screen.findAllByRole('listitem'))[0]!
    expect(card.textContent).toContain('About')
    expect(card.textContent).toContain('Acme Robotics Inc., ACME Acme Robotics Inc.')
    const instrument = within(card).getByRole('link', { name: 'ACME Acme Robotics Inc.' })
    expect(instrument.getAttribute('href')).toBe('/app/instrument/i-acme')
    expect(within(card).queryByRole('link', { name: 'Acme Robotics Inc.' })).toBeNull()
    expect(card.textContent).toContain('Legal or regulatory')
  })

  it('says nothing about companies for an item that is not tied to one', async () => {
    mockApi({
      ...ROUTES,
      'GET /api/v1/news': {
        status: 200,
        body: {
          items: [{ ...ITEM, entities: [], event_type: null }],
          next_cursor: null,
          as_of: null,
        },
      },
    })
    renderPage()
    const card = (await screen.findAllByRole('listitem'))[0]!
    expect(card.textContent).not.toContain('About')
  })
})

describe('the filter state', () => {
  it('sends nothing for a filter that is not set', () => {
    expect(newsQuery(EMPTY_FILTERS)).toEqual({})
    expect(hasFilters(EMPTY_FILTERS)).toBe(false)
    expect(hasMoreFilters(EMPTY_FILTERS)).toBe(false)
  })

  it('reads a typed time as UTC and refuses a partial one', () => {
    expect(utcInstant('2026-10-19T08:30')).toBe('2026-10-19T08:30:00Z')
    expect(utcInstant('')).toBeUndefined()
    expect(utcInstant('2026-10-19')).toBeUndefined()
    expect(utcInstant('2026-10-19T08:30:15')).toBeUndefined()
    expect(newsQuery({ ...EMPTY_FILTERS, from: '2026-10-19' })).toEqual({})
  })

  it.each([
    ['instrument', { id: 'i1', label: 'x' }],
    ['watchlistId', 'w1'],
    ['eventType', 'EARNINGS'],
    ['market', 'XNAS'],
    ['country', 'US'],
    ['language', 'en'],
    ['from', '2026-10-19T01:02'],
    ['to', '2026-10-19T01:02'],
  ] as const)('counts %s as a filter, and one behind "More filters"', (name, value) => {
    const filters = { ...EMPTY_FILTERS, [name]: value }
    expect(hasFilters(filters)).toBe(true)
    expect(hasMoreFilters(filters)).toBe(true)
  })

  it.each([
    ['q', ' fed '],
    ['sourceId', 'fed_press'],
    ['officialOnly', true],
    ['updatesOnly', true],
  ] as const)('counts %s as a filter that is not behind "More filters"', (name, value) => {
    const filters = { ...EMPTY_FILTERS, [name]: value }
    expect(hasFilters(filters)).toBe(true)
    expect(hasMoreFilters(filters)).toBe(false)
  })

  it('does not count a blank search as a filter', () => {
    expect(hasFilters({ ...EMPTY_FILTERS, q: '   ' })).toBe(false)
  })

  it('counts a filter behind "More filters" as a filter, and a blank language as none', () => {
    expect(hasFilters({ ...EMPTY_FILTERS, market: 'XNAS' })).toBe(true)
    expect(hasMoreFilters({ ...EMPTY_FILTERS, market: 'XNAS' })).toBe(true)
    expect(hasMoreFilters({ ...EMPTY_FILTERS, officialOnly: true })).toBe(false)
    expect(hasFilters({ ...EMPTY_FILTERS, officialOnly: true })).toBe(true)
    expect(hasMoreFilters({ ...EMPTY_FILTERS, language: '   ' })).toBe(false)
    expect(newsQuery({ ...EMPTY_FILTERS, language: ' tr ' })).toEqual({ language: 'tr' })
  })

  it('sends every filter under the name the API uses', () => {
    expect(
      newsQuery({
        q: ' fed ',
        sourceId: 'fed_press',
        officialOnly: true,
        updatesOnly: true,
        instrument: { id: 'i1', label: 'x' },
        watchlistId: 'w1',
        eventType: 'EARNINGS',
        market: 'XNAS',
        country: 'US',
        language: 'en',
        from: '2026-10-19T01:02',
        to: '2026-10-20T03:04',
      }),
    ).toEqual({
      q: 'fed',
      source_id: 'fed_press',
      official_only: true,
      corrections_only: true,
      instrument_id: 'i1',
      watchlist_id: 'w1',
      event_type: 'EARNINGS',
      market: 'XNAS',
      country: 'US',
      language: 'en',
      observed_from: '2026-10-19T01:02:00Z',
      observed_to: '2026-10-20T03:04:00Z',
    })
  })
})
