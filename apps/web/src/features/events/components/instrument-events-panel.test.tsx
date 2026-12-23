import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { createAppQueryClient } from '../../../app/create-app'
import { mockApi, type ApiCall } from '../../../test/mock-api'
import { InstrumentEventsPanel } from './instrument-events-panel'

const ID = '11111111-1111-4111-8111-111111111111'
const PATH = `GET /api/v1/instruments/${ID}/events`

function event(over: Record<string, unknown> = {}) {
  return {
    event_id: 'e1',
    event_type: 'REGULATORY_FILING',
    event_time: '2026-06-10T13:30:00Z',
    first_public_observed_at: '2026-06-10T13:30:30Z',
    confidence: 'STRUCTURED_PRIMARY',
    status: 'ACTIVE',
    headline: 'Initech Software Inc. filed 8-K',
    source_name: 'SEC filings',
    source_url: 'https://www.sec.gov/Archives/edgar/data/9990001/x/',
    primary_source_news_id: 'n1',
    classification_rule: 'sec.form_type',
    source_status: 'ACTIVE',
    taxonomy_version: '1',
    source_count: 1,
    scope: 'INSTRUMENT',
    entities: [
      {
        entity_type: 'ISSUER',
        issuer_id: 'i1',
        instrument_id: null,
        name: 'Initech Software Inc.',
        method: 'EXPLICIT_SOURCE_ID',
        matched_value: 'CIK 0009990001',
      },
      {
        entity_type: 'INSTRUMENT',
        issuer_id: null,
        instrument_id: ID,
        name: 'INIT Initech Software',
        method: 'CANONICAL_REGISTRY',
        matched_value: 'issuer_instrument_links',
      },
    ],
    ...over,
  }
}

function page(events: unknown[], next: string | null = null) {
  return {
    status: 200,
    body: { instrument_id: ID, redirected_from: null, events, next_cursor: next, as_of: null },
  }
}

function renderPanel() {
  return render(
    <QueryClientProvider client={createAppQueryClient()}>
      <InstrumentEventsPanel instrumentId={ID} />
    </QueryClientProvider>,
  )
}

function queries(calls: ApiCall[]): URLSearchParams[] {
  return calls.map((c) => new URL(c.request.url).searchParams)
}

describe('the events panel', () => {
  it('shows what happened, when it was known, and how each company was tied', async () => {
    mockApi({ [PATH]: page([event()]) })
    renderPanel()
    const list = await screen.findByRole('list', { name: 'Events, newest first' })
    const card = list.firstElementChild as HTMLElement // the event, not its list of companies
    expect(card.textContent).toContain('Regulatory filing')
    expect(card.textContent).toContain('SEC filings')
    expect(card.textContent).toContain('Happened 2026-06-10 13:30:00 UTC')
    expect(card.textContent).toContain('First known here 2026-06-10 13:30:30 UTC')
    expect(card.textContent).toContain('Structured data from the primary source')
    expect(card.textContent).toContain('Type decided by sec.form_type')
    // the link goes to the source itself
    const link = within(card).getByRole('link', { name: /Initech Software Inc\. filed 8-K/ })
    expect(link.getAttribute('href')).toBe('https://www.sec.gov/Archives/edgar/data/9990001/x/')
    expect(link.getAttribute('rel')).toContain('noopener')
    // and each entity says how we know, not just that we do
    const linked = within(card).getByRole('list', { name: 'Linked to' })
    expect(linked.textContent).toContain(
      'Initech Software Inc. (company), tied by an identifier in the source itself: CIK 0009990001',
    )
    expect(linked.textContent).toContain(
      'INIT Initech Software (instrument), tied by this app’s own company records',
    )
    // a table name from the registry is not something to show a reader
    expect(linked.textContent).not.toContain('issuer_instrument_links')
  })

  it('says a name or a symbol was found in the text, and exactly what was matched', async () => {
    mockApi({
      [PATH]: page([
        event({
          entities: [
            {
              entity_type: 'ISSUER',
              issuer_id: 'i1',
              instrument_id: null,
              name: 'Acme Robotics Inc.',
              method: 'ALIAS_REGISTRY',
              matched_value: 'Acme Robotics',
            },
            {
              entity_type: 'INSTRUMENT',
              issuer_id: null,
              instrument_id: ID,
              name: 'ACME Acme Robotics',
              method: 'CONTEXT_QUALIFIED_SYMBOL',
              matched_value: 'NASDAQ: ACME',
            },
          ],
        }),
      ]),
    })
    renderPanel()
    const list = await screen.findByRole('list', { name: 'Events, newest first' })
    const linked = within(list.firstElementChild as HTMLElement).getByRole('list', {
      name: 'Linked to',
    })
    expect(linked.textContent).toContain(
      'Acme Robotics Inc. (company), tied by a registered name found in the text: Acme Robotics',
    )
    expect(linked.textContent).toContain(
      'ACME Acme Robotics (instrument), tied by a symbol with its market named: NASDAQ: ACME',
    )
  })

  it('says when the item behind an event was later corrected or retracted, and nothing when it was not', async () => {
    mockApi({
      [PATH]: page([
        event({ event_id: 'e2', source_status: 'RETRACTED', headline: 'A withdrawn filing' }),
        event({ event_id: 'e3', source_status: 'UPDATED', headline: 'An edited filing' }),
        event({ event_id: 'e4', headline: 'A plain filing' }),
      ]),
    })
    renderPanel()
    const list = await screen.findByRole('list', { name: 'Events, newest first' })
    const cards = Array.from(list.children) as HTMLElement[]
    expect(cards[0]?.textContent).toContain('Retracted')
    expect(cards[0]?.textContent).toContain('A withdrawn filing') // still shown, with its headline
    expect(cards[1]?.textContent).toContain('Updated by the publisher')
    expect(cards[2]?.textContent).not.toMatch(/Retracted|Corrected|Updated by/)
  })

  it('marks an event about the company rather than this one instrument', async () => {
    mockApi({
      [PATH]: page([
        event({
          scope: 'ISSUER',
          entities: [event().entities[0]],
        }),
      ]),
    })
    renderPanel()
    expect(await screen.findByText('About the company')).toBeTruthy()
  })

  it('shows no time when the source gave none, and never a hostile link', async () => {
    mockApi({
      [PATH]: page([event({ event_time: null, source_url: 'javascript:alert(1)' })]),
    })
    renderPanel()
    const list = await screen.findByRole('list', { name: 'Events, newest first' })
    expect(list.textContent).toContain('Happened time not stated')
    expect(within(list).queryByRole('link')).toBeNull()
    expect(list.textContent).toContain('Initech Software Inc. filed 8-K') // still readable
  })

  it('reads older events by cursor, never by offset', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      [PATH]: (request) =>
        new URL(request.url).searchParams.get('cursor') === 'c1'
          ? page([event({ event_id: 'e0', headline: 'Initech Software Inc. filed 10-Q' })])
          : page([event()], 'c1'),
    })
    renderPanel()
    await user.click(await screen.findByRole('button', { name: 'Show older events' }))
    expect(await screen.findByText('Initech Software Inc. filed 10-Q')).toBeTruthy()
    const sent = queries(calls)
    expect(sent[0]?.get('cursor')).toBeNull()
    expect(sent[1]?.get('cursor')).toBe('c1')
    expect(sent.every((q) => !q.has('offset'))).toBe(true)
    expect(screen.queryByRole('button', { name: 'Show older events' })).toBeNull()
  })

  it('says why an empty list is empty, without a command to run', async () => {
    mockApi({ [PATH]: page([]) })
    renderPanel()
    expect(await screen.findByText('No events recorded for this instrument')).toBeTruthy()
    expect(screen.getByText(/does not collect events or filings by itself/)).toBeTruthy()
  })

  it('reports a failure and retries', async () => {
    const user = userEvent.setup()
    let failing = true
    mockApi({
      [PATH]: () => {
        if (failing) return { status: 500, body: { error: { code: 'INTERNAL_ERROR' } } }
        return page([event()])
      },
    })
    renderPanel()
    expect(await screen.findByText('Events are unavailable')).toBeTruthy()
    failing = false
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('list', { name: 'Events, newest first' })).toBeTruthy()
  })
})
