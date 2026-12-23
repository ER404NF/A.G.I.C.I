import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { createAppQueryClient } from '../../../app/create-app'
import { mockApi, type ApiCall } from '../../../test/mock-api'
import { EVENT_TYPE_OPTIONS, eventTypeLabel } from '../labels'
import { EventsFeed } from './events-feed'

function event(over: Record<string, unknown> = {}) {
  return {
    event_id: 'e1',
    event_type: 'CENTRAL_BANK_RATE_DECISION',
    event_time: '2026-09-16T18:00:00Z',
    first_public_observed_at: '2026-09-16T18:00:40Z',
    confidence: 'INFERRED',
    status: 'ACTIVE',
    headline: 'Federal Reserve issues FOMC statement',
    source_name: 'Federal Reserve press releases',
    source_url: 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20260916a.htm',
    primary_source_news_id: 'n1',
    classification_rule: 'fed.fomc_statement',
    taxonomy_version: '1',
    source_count: 1,
    scope: null,
    entities: [],
    ...over,
  }
}

function page(events: unknown[], next: string | null = null) {
  return { status: 200, body: { events, next_cursor: next, as_of: null } }
}

function renderFeed() {
  return render(
    <QueryClientProvider client={createAppQueryClient()}>
      <EventsFeed />
    </QueryClientProvider>,
  )
}

function queries(calls: ApiCall[]): URLSearchParams[] {
  return calls.map((c) => new URL(c.request.url).searchParams)
}

describe('the events feed', () => {
  it('lists events with their type, who published them, and how the type was decided', async () => {
    mockApi({ 'GET /api/v1/events': page([event()]) })
    renderFeed()
    const list = await screen.findByRole('list', { name: 'Events, newest first' })
    const card = list.firstElementChild as HTMLElement
    expect(card.textContent).toContain('Central bank rate decision')
    expect(card.textContent).toContain('Federal Reserve press releases')
    expect(card.textContent).toContain('Federal Reserve issues FOMC statement')
    expect(card.textContent).toContain('Inferred by this app')
    expect(card.textContent).toContain('Type decided by fed.fomc_statement')
    // a rate decision names no company, and none is invented for it
    expect(within(card).queryByRole('list', { name: 'Linked to' })).toBeNull()
  })

  it('offers every type of the taxonomy, in its order, and filters by the one chosen', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /api/v1/events': (request) =>
        new URL(request.url).searchParams.get('event_type') === 'CENTRAL_BANK_MINUTES'
          ? page([
              event({ event_id: 'e2', event_type: 'CENTRAL_BANK_MINUTES', headline: 'Minutes' }),
            ])
          : page([event()]),
    })
    renderFeed()
    const select = await screen.findByLabelText('Type of event')
    const options = within(select)
      .getAllByRole('option')
      .map((o) => o.textContent)
    expect(options[0]).toBe('All types')
    expect(options.slice(1)).toEqual(EVENT_TYPE_OPTIONS.map(eventTypeLabel))
    expect(EVENT_TYPE_OPTIONS).toHaveLength(27)
    await user.selectOptions(select, 'CENTRAL_BANK_MINUTES')
    expect(await screen.findByText('Minutes')).toBeTruthy()
    const sent = queries(calls)
    expect(sent[0]?.has('event_type')).toBe(false)
    expect(sent.at(-1)?.get('event_type')).toBe('CENTRAL_BANK_MINUTES')
    await user.click(screen.getByRole('button', { name: 'Clear filter' }))
    expect(await screen.findByText('Federal Reserve issues FOMC statement')).toBeTruthy()
  })

  it('says why the feed is empty, differently when a type is chosen', async () => {
    const user = userEvent.setup()
    mockApi({ 'GET /api/v1/events': page([]) })
    renderFeed()
    expect(await screen.findByText('No events have been recorded yet')).toBeTruthy()
    expect(screen.getByText(/does not collect events by itself/)).toBeTruthy()
    await user.selectOptions(screen.getByLabelText('Type of event'), 'EARNINGS')
    expect(await screen.findByText('No events of this type')).toBeTruthy()
  })

  it('reads older events by cursor, never by offset', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /api/v1/events': (request) =>
        new URL(request.url).searchParams.get('cursor') === 'c1'
          ? page([event({ event_id: 'e0', headline: 'An older statement' })])
          : page([event()], 'c1'),
    })
    renderFeed()
    await user.click(await screen.findByRole('button', { name: 'Show older events' }))
    expect(await screen.findByText('An older statement')).toBeTruthy()
    const sent = queries(calls)
    expect(sent[1]?.get('cursor')).toBe('c1')
    expect(sent.every((q) => !q.has('offset'))).toBe(true)
  })

  it('reports a failure and retries', async () => {
    const user = userEvent.setup()
    let failing = true
    mockApi({
      'GET /api/v1/events': () =>
        failing ? { status: 500, body: { error: { code: 'INTERNAL_ERROR' } } } : page([event()]),
    })
    renderFeed()
    expect(await screen.findByText('Events are unavailable')).toBeTruthy()
    failing = false
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('list', { name: 'Events, newest first' })).toBeTruthy()
  })

  it('shows an unknown type as the server sent it instead of hiding it', () => {
    expect(eventTypeLabel('SOMETHING_NEW')).toBe('Something new')
    expect(eventTypeLabel('M_AND_A')).toBe('Mergers and acquisitions')
  })
})
