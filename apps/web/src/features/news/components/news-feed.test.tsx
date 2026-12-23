import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { createAppQueryClient } from '../../../app/create-app'
import { mockApi, type ApiCall } from '../../../test/mock-api'
import type { NewsSource } from '../../../services/news.service'
import { newsWait } from './news-empty'
import { NewsPage } from '../../../pages/news/news-page'

function item(over: Record<string, unknown> = {}) {
  return {
    news_id: 'n1',
    source_id: 'fed_press',
    source_name: 'Federal Reserve press releases',
    authority_class: 'PRIMARY_CENTRAL_BANK',
    is_official: true,
    title: 'Federal Reserve issues FOMC statement',
    summary: 'The Committee decided to maintain the target range.',
    language: 'en',
    canonical_url: 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20261018a.htm',
    published_at: '2026-10-18T18:00:00Z',
    published_at_original: 'Sun, 18 Oct 2026 18:00:00 GMT',
    published_at_confidence: 'EXPLICIT_OFFSET',
    source_updated_at: null,
    first_observed_at: '2026-10-18T18:00:40Z',
    last_observed_at: '2026-10-18T18:10:40Z',
    availability: 'LIVE',
    status: 'ACTIVE',
    current_revision: 1,
    flags: [],
    event_type: null,
    entities: [],
    ...over,
  }
}

function page(items: unknown[], next: string | null = null) {
  return { status: 200, body: { items, next_cursor: next, as_of: null } }
}

const SOURCES = {
  status: 200,
  body: {
    sources: [
      {
        source_id: 'fed_press',
        display_name: 'Federal Reserve press releases',
        authority_class: 'PRIMARY_CENTRAL_BANK',
        is_official: true,
        copyright_policy: 'STORE_PAYLOAD',
        enabled: true,
        feeds: [
          {
            url: 'https://www.federalreserve.gov/feeds/press_all.xml',
            poll_interval_seconds: 600,
            health: 'HEALTHY',
            reason: 'polling normally',
            last_success_at: '2026-10-19T02:02:08Z',
            last_new_item_at: '2026-10-19T02:02:08Z',
            consecutive_failures: 0,
            circuit_open_until: null,
            items_last_24h: 20,
            failures_last_24h: 0,
          },
        ],
      },
      {
        source_id: 'paper',
        display_name: 'A newspaper',
        authority_class: 'NEWS_PUBLISHER',
        is_official: false,
        copyright_policy: 'METADATA_ONLY',
        enabled: true,
        feeds: [
          {
            url: 'https://news.example.com/feed.xml',
            poll_interval_seconds: 600,
            health: 'RATE_LIMITED',
            reason: 'the source is rate limiting us',
            last_success_at: null,
            last_new_item_at: null,
            consecutive_failures: 2,
            circuit_open_until: '2026-10-19T03:00:00Z',
            items_last_24h: 0,
            failures_last_24h: 2,
          },
        ],
      },
    ],
  },
}

function renderPage() {
  return render(
    <MemoryRouter>
      <QueryClientProvider client={createAppQueryClient()}>
        <NewsPage />
      </QueryClientProvider>
    </MemoryRouter>,
  )
}

function feedQueries(calls: ApiCall[]): URLSearchParams[] {
  return calls
    .filter((c) => c.path === '/api/v1/news')
    .map((c) => new URL(c.request.url).searchParams)
}

describe('the feed', () => {
  it('shows each item with its source, the two different times, and a safe link', async () => {
    mockApi({ 'GET /api/v1/news': page([item()]), 'GET /api/v1/news/sources': SOURCES })
    renderPage()
    const list = await screen.findByRole('list', { name: 'News, newest first' })
    const card = within(list).getByRole('listitem')
    expect(card.textContent).toContain('Federal Reserve press releases')
    expect(card.textContent).toContain('Official')
    expect(card.textContent).toContain('The Committee decided to maintain the target range.')
    expect(card.textContent).toContain('Published 2026-10-18 18:00:00 UTC')
    expect(card.textContent).toContain('First seen here 2026-10-18 18:00:40 UTC')
    const link = within(card).getByRole('link', { name: /FOMC statement/ })
    expect(link.getAttribute('href')).toContain('federalreserve.gov')
    expect(link.getAttribute('rel')).toBe('noopener noreferrer')
    expect(link.getAttribute('target')).toBe('_blank')
  })

  it('says when the publisher gave no usable time instead of showing a guess', async () => {
    mockApi({
      'GET /api/v1/news': page([
        item({
          published_at: null,
          published_at_original: '2026-10-18 15:30:00',
          published_at_confidence: 'UNKNOWN_ZONE',
        }),
        item({
          news_id: 'n2',
          title: 'No time at all',
          published_at: null,
          published_at_original: null,
        }),
      ]),
      'GET /api/v1/news/sources': SOURCES,
    })
    renderPage()
    const list = await screen.findByRole('list', { name: 'News, newest first' })
    const [first, second] = within(list).getAllByRole('listitem')
    expect(first?.textContent).toContain('2026-10-18 15:30:00 (zone not stated)')
    expect(second?.textContent).toContain('Published not stated')
  })

  it('never renders a hostile link, and shows an unofficial source without the Official mark', async () => {
    mockApi({
      'GET /api/v1/news': page([
        item({
          canonical_url: 'javascript:alert(1)',
          is_official: false,
          authority_class: 'NEWS_PUBLISHER',
          source_name: 'A newspaper',
        }),
      ]),
      'GET /api/v1/news/sources': SOURCES,
    })
    renderPage()
    const card = within(await screen.findByRole('list', { name: 'News, newest first' })).getByRole(
      'listitem',
    )
    expect(within(card).queryByRole('link')).toBeNull()
    expect(card.textContent).not.toContain('Official')
    expect(card.textContent).toContain('Federal Reserve issues FOMC statement') // still readable
  })

  it('shows the type of the event an item is the source of, and nothing for one that is not', async () => {
    mockApi({
      'GET /api/v1/news': page([
        item({ news_id: 'n1', event_type: 'CENTRAL_BANK_RATE_DECISION' }),
        item({ news_id: 'n2', title: 'An untyped headline' }),
      ]),
      'GET /api/v1/news/sources': SOURCES,
    })
    renderPage()
    const cards = await screen.findAllByRole('listitem')
    expect(cards[0]?.textContent).toContain('Central bank rate decision')
    expect(cards[1]?.textContent).not.toContain('Central bank')
  })

  it('has an Events tab that loads the events only when it is opened', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /api/v1/news': page([item()]),
      'GET /api/v1/news/sources': SOURCES,
      'GET /api/v1/events': { status: 200, body: { events: [], next_cursor: null, as_of: null } },
    })
    renderPage()
    await screen.findAllByRole('listitem')
    expect(calls.some((c) => c.path === '/api/v1/events')).toBe(false)
    await user.click(screen.getByRole('tab', { name: 'Events' }))
    expect(await screen.findByText('No events have been recorded yet')).toBeTruthy()
    expect(calls.some((c) => c.path === '/api/v1/events')).toBe(true)
  })

  it('marks an item the publisher changed after publishing', async () => {
    mockApi({
      'GET /api/v1/news': page([item({ status: 'UPDATED', current_revision: 2 })]),
      'GET /api/v1/news/sources': SOURCES,
    })
    renderPage()
    expect((await screen.findByRole('list', { name: 'News, newest first' })).textContent).toContain(
      'Updated by the publisher',
    )
  })

  it('reads older items by cursor, never by offset', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /api/v1/news': (request) => {
        const cursor = new URL(request.url).searchParams.get('cursor')
        return cursor
          ? page([item({ news_id: 'n2', title: 'An older headline' })])
          : page([item()], 'CURSOR-1')
      },
      'GET /api/v1/news/sources': SOURCES,
    })
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Show older news' }))
    await screen.findByText('An older headline')
    const queries = feedQueries(calls)
    expect(queries.at(-1)?.get('cursor')).toBe('CURSOR-1')
    expect(queries.every((q) => !q.has('offset'))).toBe(true)
    expect(screen.queryByRole('button', { name: 'Show older news' })).toBeNull() // no more pages
  })
})

describe('the filters', () => {
  it('sends a search after a pause in typing, and the other filters at once', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /api/v1/news': page([item()]),
      'GET /api/v1/news/sources': SOURCES,
    })
    renderPage()
    await screen.findByRole('list', { name: 'News, newest first' })
    await user.type(screen.getByLabelText('Search headlines'), 'FOMC')
    await waitFor(() => expect(feedQueries(calls).some((q) => q.get('q') === 'FOMC')).toBe(true))
    // typing "FOMC" did not make a request per keystroke
    expect(
      feedQueries(calls)
        .filter((q) => q.has('q'))
        .map((q) => q.get('q')),
    ).toEqual(['FOMC'])

    await user.selectOptions(screen.getByLabelText('Source'), 'fed_press')
    await user.click(screen.getByLabelText('Official sources only'))
    await user.click(screen.getByLabelText('Changed after publishing'))
    await waitFor(() => {
      const last = feedQueries(calls).at(-1)
      expect(last?.get('source_id')).toBe('fed_press')
      expect(last?.get('official_only')).toBe('true')
      expect(last?.get('corrections_only')).toBe('true')
      expect(last?.get('q')).toBe('FOMC')
    })
  })

  it('offers only the sources that exist and can clear everything at once', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /api/v1/news': page([item()]),
      'GET /api/v1/news/sources': SOURCES,
    })
    renderPage()
    await screen.findByRole('list', { name: 'News, newest first' })
    const source = screen.getByLabelText('Source') as HTMLSelectElement
    expect(Array.from(source.options).map((o) => o.textContent)).toEqual([
      'All sources',
      'Federal Reserve press releases',
      'A newspaper',
    ])
    expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull()
    await user.click(screen.getByLabelText('Official sources only'))
    await user.click(await screen.findByRole('button', { name: 'Clear filters' }))
    // the unfiltered feed is already cached, so clearing shows it again without a new request
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Clear filters' })).toBeNull())
    expect(feedQueries(calls).some((q) => q.get('official_only') === 'true')).toBe(true)
    expect((screen.getByLabelText('Official sources only') as HTMLInputElement).checked).toBe(false)
  })
})

describe('empty and failing feeds', () => {
  it('says that news is being collected and can take a few minutes', async () => {
    mockApi({ 'GET /api/v1/news': page([]), 'GET /api/v1/news/sources': SOURCES })
    renderPage()
    expect(await screen.findByText('News is being collected')).toBeTruthy()
    expect(screen.getByText(/can take a few minutes/)).toBeTruthy()
  })

  it('says something else when the computer is offline', async () => {
    const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
    mockApi({ 'GET /api/v1/news': page([]), 'GET /api/v1/news/sources': SOURCES })
    renderPage()
    expect(await screen.findByText('This computer is offline')).toBeTruthy()
    expect(screen.queryByText('News is being collected')).toBeNull()
    online.mockRestore()
  })

  it('tells feeds that fail from feeds that were never read or are switched off', () => {
    const source = (enabled: boolean, failures: number[]) =>
      ({ enabled, feeds: failures.map((f) => ({ consecutive_failures: f })) }) as NewsSource
    expect(newsWait([source(true, [2, 1])], true)).toBe('failing')
    expect(newsWait([source(true, [2, 0])], true)).toBe('collecting')
    expect(newsWait([source(false, [0])], true)).toBe('off')
    expect(newsWait(undefined, true)).toBe('unknown')
    expect(newsWait([source(true, [2])], false)).toBe('offline')
  })

  it('says a filtered feed matched nothing, not that nothing was collected', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/v1/news': (request) =>
        new URL(request.url).searchParams.has('official_only') ? page([]) : page([item()]),
      'GET /api/v1/news/sources': SOURCES,
    })
    renderPage()
    await screen.findByRole('list', { name: 'News, newest first' })
    await user.click(screen.getByLabelText('Official sources only'))
    expect(await screen.findByText('Nothing matches these filters')).toBeTruthy()
  })

  it('reports a failure and retries', async () => {
    const user = userEvent.setup()
    let attempts = 0
    mockApi({
      'GET /api/v1/news': () => {
        attempts += 1
        return attempts === 1
          ? { status: 500, body: { error: { code: 'INTERNAL_ERROR', message: 'x' } } }
          : page([item()])
      },
      'GET /api/v1/news/sources': SOURCES,
    })
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('list', { name: 'News, newest first' })).toBeTruthy()
  })
})

describe('details', () => {
  it('opens every version of an item, with how far its time can be trusted', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/v1/news': page([item({ status: 'UPDATED', current_revision: 2 })]),
      'GET /api/v1/news/sources': SOURCES,
      'GET /api/v1/news/n1': {
        status: 200,
        body: {
          item: item({ status: 'UPDATED', current_revision: 2 }),
          revisions: [
            {
              revision_number: 1,
              observed_at: '2026-10-18T18:00:40Z',
              title: 'Fed holds rates',
              summary: null,
              content_hash: 'a',
              source_updated_at: null,
              status: 'ACTIVE',
              basis: 'PUBLISHER_FEED',
              note: null,
            },
            {
              revision_number: 2,
              observed_at: '2026-10-18T18:30:00Z',
              title: 'Fed holds rates, 9-2',
              summary: null,
              content_hash: 'b',
              source_updated_at: null,
              status: 'UPDATED',
              basis: 'PUBLISHER_FEED',
              note: null,
            },
          ],
          copyright_policy: 'METADATA_ONLY',
          note: 'Every revision is kept.',
        },
      },
    })
    renderPage()
    await user.click(await screen.findByRole('button', { name: /Details and versions/ }))
    const dialog = await screen.findByRole('dialog')
    await waitFor(() => expect(dialog.textContent).toContain('Versions (2)'))
    const text = dialog.textContent ?? ''
    expect(text).toContain('Fed holds rates')
    expect(text).toContain('Fed holds rates, 9-2') // the correction does not hide the original
    expect(text).toContain('the publisher gave an exact time')
    expect(text).toContain('nothing here was known before it')
    expect(text).toContain('keeps only the headline, snippet, link and a fingerprint')
    expect(text).toContain('seen in the feed')
  })

  it('shows a retraction as its own version, with who recorded it and why, beside the original', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/v1/news': page([item({ status: 'RETRACTED', current_revision: 2 })]),
      'GET /api/v1/news/sources': SOURCES,
      'GET /api/v1/news/n1': {
        status: 200,
        body: {
          item: item({ status: 'RETRACTED', current_revision: 2 }),
          revisions: [
            {
              revision_number: 1,
              observed_at: '2026-10-18T18:00:40Z',
              title: 'Fed raises rates',
              summary: null,
              content_hash: 'a',
              source_updated_at: null,
              status: 'ACTIVE',
              basis: 'PUBLISHER_FEED',
              note: null,
            },
            {
              revision_number: 2,
              observed_at: '2026-10-18T18:40:00Z',
              title: 'Fed raises rates',
              summary: null,
              content_hash: 'a',
              source_updated_at: null,
              status: 'RETRACTED',
              basis: 'OPERATOR',
              note: 'The bank said the headline was issued in error.',
            },
          ],
          copyright_policy: 'METADATA_ONLY',
          note: 'Every revision is kept.',
        },
      },
    })
    renderPage()
    // the card says so before anything is opened
    const card = (await screen.findAllByRole('listitem'))[0]
    expect(card?.textContent).toContain('Retracted')
    await user.click(await screen.findByRole('button', { name: /Details and versions/ }))
    const dialog = await screen.findByRole('dialog')
    await waitFor(() => expect(dialog.textContent).toContain('Versions (2)'))
    const versions = within(dialog).getAllByRole('listitem')
    expect(versions).toHaveLength(2)
    expect(versions[0]?.textContent).toContain('seen in the feed')
    expect(versions[0]?.textContent).not.toContain('Retracted') // the original claim stands as it was
    expect(versions[1]?.textContent).toContain('Retracted')
    expect(versions[1]?.textContent).toContain('recorded by a person')
    expect(versions[1]?.textContent).toContain(
      'Note: The bank said the headline was issued in error.',
    )
  })
})

describe('sources', () => {
  it('shows each feed with its health and a plain reason', async () => {
    const user = userEvent.setup()
    mockApi({ 'GET /api/v1/news': page([item()]), 'GET /api/v1/news/sources': SOURCES })
    renderPage()
    await user.click(await screen.findByRole('tab', { name: 'Sources' }))
    const text =
      (await screen.findByText('A newspaper', { selector: 'h3' })).closest('li')?.textContent ?? ''
    expect(text).toContain('Rate limited')
    expect(text).toContain('the source is rate limiting us')
    expect(text).toContain('Last successful read never')
    expect(text).toContain('2 failed reads')
    const official = (
      await screen.findByText('Federal Reserve press releases', { selector: 'h3' })
    ).closest('li')
    expect(official?.textContent).toContain('Central bank · official')
    expect(official?.textContent).toContain('Healthy')
    expect(official?.textContent).toContain('20 new in 24 hours')
  })

  function latencyBody(over: Record<string, unknown> = {}) {
    const leg = (count: number, p50: number | null, p90: number | null, p95: number | null) => ({
      count,
      p50_seconds: p50,
      p90_seconds: p90,
      p95_seconds: p95,
      max_seconds: p95,
    })
    return {
      window_from: '2026-10-12T00:00:00Z',
      window_to: '2026-10-19T00:00:00Z',
      live_delivery: null,
      unmeasured: ['WebSocket → UI render (the browser’s own clock)'],
      observe_to_persist_p95_target_seconds: 2,
      note: 'x',
      sources: [
        {
          source_id: 'fed_press',
          source_name: 'Federal Reserve press releases',
          items: 20,
          publish_to_first_observed: leg(18, 42, 150, 186),
          observe_to_persist: leg(20, 0.1, 0.3, 0.42),
          publisher_clock_ahead: 2,
          backlog_items: 0,
          ...over,
        },
      ],
    }
  }

  it('says how late each source was, in plain units, and what is not under this app’s control', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/v1/news': page([item()]),
      'GET /api/v1/news/sources': SOURCES,
      'GET /api/v1/news/latency': { status: 200, body: latencyBody() },
    })
    renderPage()
    await user.click(await screen.findByRole('tab', { name: 'Sources' }))
    const official = (
      await screen.findByText('Federal Reserve press releases', { selector: 'h3' })
    ).closest('li')
    await waitFor(() => expect(official?.textContent).toContain('Last 7 days, 20 items.'))
    const text = official?.textContent ?? ''
    expect(text).toContain("Seen a median of 42 s after the publisher's time")
    expect(text).toContain('95% within 3.1 min; 18 with a usable publisher time')
    expect(text).toContain('Stored within 0.4 s of being seen (95%)')
    expect(text).toContain('2 stamped later than we saw them and are not counted')
    expect(text).toContain(
      "the feed's own delay and our polling interval, which this app does not control",
    )
  })

  it('says so when a source has no items in the week, or none with a usable publisher time', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/v1/news': page([item()]),
      'GET /api/v1/news/sources': SOURCES,
      'GET /api/v1/news/latency': {
        status: 200,
        body: latencyBody({
          items: 3,
          publish_to_first_observed: {
            count: 0,
            p50_seconds: null,
            p90_seconds: null,
            p95_seconds: null,
            max_seconds: null,
          },
          publisher_clock_ahead: 0,
          backlog_items: 0,
        }),
      },
    })
    renderPage()
    await user.click(await screen.findByRole('tab', { name: 'Sources' }))
    const paper = (await screen.findByText('A newspaper', { selector: 'h3' })).closest('li')
    const official = (
      await screen.findByText('Federal Reserve press releases', { selector: 'h3' })
    ).closest('li')
    await waitFor(() => expect(official?.textContent).toContain('Last 7 days, 3 items.'))
    expect(official?.textContent).toContain('No item carried a publisher time with a known zone.')
    expect(paper?.textContent).toContain('No items were first seen in the last 7 days.')
  })

  it('says how much of what it saw was the feed’s history, and what that does to the numbers', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/v1/news': page([item()]),
      'GET /api/v1/news/sources': SOURCES,
      'GET /api/v1/news/latency': { status: 200, body: latencyBody({ backlog_items: 15 }) },
    })
    renderPage()
    await user.click(await screen.findByRole('tab', { name: 'Sources' }))
    const official = (
      await screen.findByText('Federal Reserve press releases', { selector: 'h3' })
    ).closest('li')
    await waitFor(() => expect(official?.textContent).toContain('Last 7 days, 20 items.'))
    expect(official?.textContent).toContain(
      '15 already on the feed when it was first read are history, not delay, and are not counted.',
    )
  })

  it('does not call a feed’s first read slow, and says there is nothing to measure yet', async () => {
    const user = userEvent.setup()
    const none = {
      count: 0,
      p50_seconds: null,
      p90_seconds: null,
      p95_seconds: null,
      max_seconds: null,
    }
    mockApi({
      'GET /api/v1/news': page([item()]),
      'GET /api/v1/news/sources': SOURCES,
      'GET /api/v1/news/latency': {
        status: 200,
        body: latencyBody({
          items: 3,
          backlog_items: 3,
          publish_to_first_observed: none,
          publisher_clock_ahead: 0,
        }),
      },
    })
    renderPage()
    await user.click(await screen.findByRole('tab', { name: 'Sources' }))
    const official = (
      await screen.findByText('Federal Reserve press releases', { selector: 'h3' })
    ).closest('li')
    await waitFor(() => expect(official?.textContent).toContain('Last 7 days, 3 items.'))
    expect(official?.textContent).toContain(
      'Everything seen so far was already on the feed when it was first read, so there is no delay to measure yet.',
    )
    expect(official?.textContent).not.toContain('publisher time with a known zone')
    expect(official?.textContent).not.toContain('are history, not delay') // said once, not twice
  })

  it('says live delivery is switched off, and that the page then polls', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/v1/news': page([item()]),
      'GET /api/v1/news/sources': SOURCES,
      'GET /api/v1/news/latency': { status: 200, body: latencyBody() },
    })
    renderPage()
    await user.click(await screen.findByRole('tab', { name: 'Sources' }))
    expect(
      await screen.findByText(/Live delivery of new events is switched off.*once a minute/),
    ).toBeTruthy()
  })

  it('says live delivery is on but has delivered nothing yet, not that it took no time', async () => {
    const user = userEvent.setup()
    const body = {
      ...latencyBody(),
      live_delivery: {
        count: 0,
        p50_seconds: null,
        p90_seconds: null,
        p95_seconds: null,
        max_seconds: null,
      },
    }
    mockApi({
      'GET /api/v1/news': page([item()]),
      'GET /api/v1/news/sources': SOURCES,
      'GET /api/v1/news/latency': { status: 200, body },
    })
    renderPage()
    await user.click(await screen.findByRole('tab', { name: 'Sources' }))
    const line = await screen.findByText(/Live delivery is on\. No event has been delivered/)
    expect(line.textContent).toContain('has not been measured yet')
    expect(screen.queryByText(/switched off/)).toBeNull()
  })

  it('says how long events waited for the open connection, in plain units, and what is not measured', async () => {
    const user = userEvent.setup()
    const body = {
      ...latencyBody(),
      live_delivery: {
        count: 12,
        p50_seconds: 0.4,
        p90_seconds: 0.7,
        p95_seconds: 0.8,
        max_seconds: 1.6,
      },
    }
    mockApi({
      'GET /api/v1/news': page([item()]),
      'GET /api/v1/news/sources': SOURCES,
      'GET /api/v1/news/latency': { status: 200, body },
    })
    renderPage()
    await user.click(await screen.findByRole('tab', { name: 'Sources' }))
    const line = await screen.findByText(/Live delivery is on\. Since this app started/)
    expect(line.textContent).toContain('12 new events reached the open browser connection')
    expect(line.textContent).toContain('a median of 0.4 s after being stored (95% within 0.8 s)')
    expect(line.textContent).toContain('The time the browser takes to draw it is not measured.')
  })

  it('says no items, not a lateness of nothing, for a source the response lists with zero items', async () => {
    const user = userEvent.setup()
    const body = latencyBody()
    body.sources.push({
      ...body.sources[0],
      source_id: 'paper',
      source_name: 'A newspaper',
      items: 0,
      publish_to_first_observed: {
        count: 0,
        p50_seconds: null,
        p90_seconds: null,
        p95_seconds: null,
        max_seconds: null,
      },
      observe_to_persist: {
        count: 0,
        p50_seconds: null,
        p90_seconds: null,
        p95_seconds: null,
        max_seconds: null,
      },
      publisher_clock_ahead: 0,
      backlog_items: 0,
    })
    mockApi({
      'GET /api/v1/news': page([item()]),
      'GET /api/v1/news/sources': SOURCES,
      'GET /api/v1/news/latency': { status: 200, body },
    })
    renderPage()
    await user.click(await screen.findByRole('tab', { name: 'Sources' }))
    const paper = (await screen.findByText('A newspaper', { selector: 'h3' })).closest('li')
    await waitFor(() =>
      expect(paper?.textContent).toContain('No items were first seen in the last 7 days.'),
    )
    expect(paper?.textContent).not.toContain('Last 7 days, 0 items')
    expect(paper?.textContent).not.toContain('publisher time with a known zone')
  })
})
