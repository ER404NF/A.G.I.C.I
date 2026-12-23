import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { createAppQueryClient } from '../../../app/create-app'
import { mockApi, type ApiCall } from '../../../test/mock-api'
import { ScheduledEvents } from './scheduled-events'

const PATH = 'GET /api/v1/scheduled-events'

function revision(over: Record<string, unknown> = {}) {
  return {
    revision_number: 1,
    observed_at: '2026-10-19T12:00:00Z',
    window_start: '2026-12-16T19:00:00Z',
    window_end: null,
    time_precision: 'EXACT',
    status: 'CONFIRMED',
    basis: 'The Fed’s published meeting calendar.',
    source_url: null,
    source_published_at: null,
    note: null,
    ...over,
  }
}

function entry(over: Record<string, unknown> = {}, current = revision(), history = [current]) {
  return {
    scheduled_event_id: 'e1',
    calendar_key: 'fomc-2026-12',
    title: 'FOMC meeting',
    expected_event_type: 'CENTRAL_BANK_RATE_DECISION',
    issuer_id: null,
    issuer_name: null,
    first_recorded_at: history[0]?.observed_at ?? current.observed_at,
    current,
    history,
    ...over,
  }
}

function page(entries: unknown[], next: string | null = null) {
  return {
    status: 200,
    body: { scheduled_events: entries, next_cursor: next, as_of: null, note: 'x' },
  }
}

function renderTab() {
  return render(
    <QueryClientProvider client={createAppQueryClient()}>
      <ScheduledEvents />
    </QueryClientProvider>,
  )
}

function queries(calls: ApiCall[]): URLSearchParams[] {
  return calls
    .filter((c) => c.path === '/api/v1/scheduled-events')
    .map((c) => new URL(c.request.url).searchParams)
}

describe('the scheduled events tab', () => {
  it('lists what is scheduled, soonest first, saying what kind it is and how firm', async () => {
    mockApi({
      [PATH]: page([
        entry(
          { calendar_key: 'cpi', title: 'CPI release', expected_event_type: 'INFLATION_RELEASE' },
          revision({ window_start: '2026-11-12T13:30:00Z' }),
        ),
        entry({ title: 'FOMC meeting' }),
      ]),
    })
    renderTab()
    const list = await screen.findByRole('list', { name: 'Scheduled events, soonest first' })
    const cards = within(list).getAllByRole('listitem')
    expect(cards).toHaveLength(2)
    expect(cards[0]?.textContent).toContain('CPI release')
    expect(cards[0]?.textContent).toContain('Inflation release')
    expect(cards[0]?.textContent).toContain('Scheduled for 2026-11-12 13:30:00 UTC')
    expect(cards[1]?.textContent).toContain('FOMC meeting')
    expect(cards[1]?.textContent).toContain('Confirmed')
    expect(cards[1]?.textContent).toContain('Central bank rate decision')
    expect(cards[1]?.textContent).toContain('Source: The Fed’s published meeting calendar.')
    expect(cards[1]?.textContent).not.toContain('..') // a basis that ends in a full stop is not doubled
    expect(cards[1]?.textContent).toContain('First recorded here 2026-10-19 12:00:00 UTC')
    // nothing was revised, so there is no history to open and nothing claims a move
    expect(cards[1]?.textContent).not.toContain('Moved from')
    expect(within(cards[1] as HTMLElement).queryByText(/^History/)).toBeNull()
  })

  it('never narrows a window to its start, and says that it is a window', async () => {
    mockApi({
      [PATH]: page([
        entry(
          {
            title: 'Acme Q3 earnings',
            expected_event_type: 'EARNINGS',
            issuer_name: 'Acme Robotics Inc.',
          },
          revision({
            window_start: '2026-10-28T20:00:00Z',
            window_end: '2026-10-28T23:00:00Z',
            time_precision: 'WINDOW',
            status: 'EXPECTED',
          }),
        ),
      ]),
    })
    renderTab()
    const card = (await screen.findByText('Acme Q3 earnings')).closest('li')
    expect(card?.textContent).toContain(
      'Scheduled for between 2026-10-28 20:00:00 UTC and 2026-10-28 23:00:00 UTC (a window, not a time)',
    )
    expect(card?.textContent).toContain('Expected')
    expect(card?.textContent).toContain('About Acme Robotics Inc.')
  })

  it('keeps and shows where a date moved from, and every revision with its source and note', async () => {
    const first = revision()
    const second = revision({
      revision_number: 2,
      observed_at: '2026-10-22T09:00:00Z',
      window_start: '2026-12-17T19:00:00Z',
      basis: 'Press release of the change.',
      note: 'The Fed moved the meeting a day.',
    })
    mockApi({ [PATH]: page([entry({}, second, [first, second])]) })
    const user = userEvent.setup()
    renderTab()
    const card = (await screen.findByText('FOMC meeting')).closest('li') as HTMLElement
    expect(card.textContent).toContain('Scheduled for 2026-12-17 19:00:00 UTC')
    expect(card.textContent).toContain('Moved from 2026-12-16 19:00:00 UTC.')
    expect(card.textContent).not.toContain('before.') // only the time changed, not the firmness
    expect(card.textContent).toContain('First recorded here 2026-10-19 12:00:00 UTC')
    expect(card.textContent).toContain('last changed 2026-10-22 09:00:00 UTC')
    expect(card.textContent).toContain('Note: The Fed moved the meeting a day.')
    await user.click(within(card).getByText('History (2 revisions)'))
    const history = within(card).getByRole('list', { name: 'History of FOMC meeting' })
    const rows = within(history).getAllByRole('listitem')
    expect(rows[0]?.textContent).toContain('Revision 1, recorded 2026-10-19 12:00:00 UTC')
    expect(rows[0]?.textContent).toContain('2026-12-16 19:00:00 UTC')
    expect(rows[1]?.textContent).toContain('Revision 2, recorded 2026-10-22 09:00:00 UTC')
    expect(rows[1]?.textContent).toContain('Press release of the change.')
  })

  it('does not say a date moved when only its firmness changed, and says what it was', async () => {
    const first = revision({ status: 'EXPECTED' })
    const second = revision({ revision_number: 2, observed_at: '2026-10-21T09:00:00Z' })
    mockApi({ [PATH]: page([entry({}, second, [first, second])]) })
    renderTab()
    const card = (await screen.findByText('FOMC meeting')).closest('li')
    expect(card?.textContent).not.toContain('Moved from')
    expect(card?.textContent).toContain('Was expected before.')
  })

  it('reads a cancelled entry as something that was scheduled, not something that is', async () => {
    const first = revision()
    const second = revision({
      revision_number: 2,
      observed_at: '2026-10-23T09:00:00Z',
      status: 'CANCELLED',
    })
    mockApi({ [PATH]: page([entry({}, second, [first, second])]) })
    const user = userEvent.setup()
    renderTab()
    await user.click(await screen.findByLabelText('Include cancelled'))
    const card = (await screen.findByText('FOMC meeting')).closest('li')
    expect(card?.textContent).toContain('Cancelled')
    expect(card?.textContent).toContain('Was scheduled for 2026-12-16 19:00:00 UTC')
    expect(card?.textContent).not.toContain('Scheduled for 2026-12-16')
    expect(card?.textContent).toContain('Was confirmed before.')
  })

  it('links the source only when it is a plain https page', async () => {
    mockApi({
      [PATH]: page([
        entry({ title: 'Safe' }, revision({ source_url: 'https://www.federalreserve.gov/x.htm' })),
        entry(
          { scheduled_event_id: 'e2', title: 'Hostile' },
          revision({ source_url: 'javascript:alert(1)' }),
        ),
      ]),
    })
    renderTab()
    const safe = (await screen.findByText('Safe')).closest('li') as HTMLElement
    const link = within(safe).getByRole('link', { name: 'the page' })
    expect(link.getAttribute('href')).toBe('https://www.federalreserve.gov/x.htm')
    expect(link.getAttribute('rel')).toContain('noopener')
    const hostile = (await screen.findByText('Hostile')).closest('li') as HTMLElement
    expect(within(hostile).queryByRole('link')).toBeNull()
  })

  it('asks from now for the upcoming calendar, from thirty days ago for the recent one, and for cancelled ones only on request', async () => {
    const calls = mockApi({ [PATH]: page([entry()]) })
    const user = userEvent.setup()
    const before = Date.now()
    renderTab()
    await screen.findByText('FOMC meeting')
    const first = queries(calls)[0]
    expect(first?.get('limit')).toBe('50')
    expect(first?.has('include_cancelled')).toBe(false)
    expect(Math.abs(Date.parse(first?.get('from') ?? '') - before)).toBeLessThan(5_000)

    await user.selectOptions(screen.getByLabelText('Show'), 'recent')
    await waitFor(() => expect(queries(calls).length).toBeGreaterThan(1))
    const recent = queries(calls).at(-1)
    const gap = before - Date.parse(recent?.get('from') ?? '')
    expect(gap).toBeGreaterThan(29.9 * 86_400_000)
    expect(gap).toBeLessThan(30.1 * 86_400_000)

    await user.click(screen.getByLabelText('Include cancelled'))
    await waitFor(() => expect(queries(calls).at(-1)?.get('include_cancelled')).toBe('true'))
  })

  it('pages by the cursor the server issued', async () => {
    const calls = mockApi({
      [PATH]: (request) =>
        new URL(request.url).searchParams.get('cursor') === 'next-page'
          ? page([entry({ scheduled_event_id: 'e2', title: 'Later meeting' })])
          : page([entry()], 'next-page'),
    })
    const user = userEvent.setup()
    renderTab()
    await screen.findByText('FOMC meeting')
    await user.click(screen.getByRole('button', { name: 'Show later entries' }))
    await screen.findByText('Later meeting')
    expect(queries(calls).at(-1)?.get('cursor')).toBe('next-page')
    expect(screen.queryByRole('button', { name: 'Show later entries' })).toBeNull()
  })

  it('says the calendar is empty and why, instead of inventing entries', async () => {
    mockApi({ [PATH]: page([]) })
    renderTab()
    expect(await screen.findByText('Nothing is scheduled')).toBeTruthy()
    expect(
      screen.getByText(/does not collect a calendar by itself. Nothing is guessed/),
    ).toBeTruthy()
    expect(screen.queryByRole('list', { name: /Scheduled events/ })).toBeNull()
  })

  it('says when the calendar cannot be loaded and offers another try', async () => {
    let fail = true
    mockApi({
      [PATH]: () =>
        fail
          ? { status: 500, body: { error: { code: 'INTERNAL', message: 'x' } } }
          : page([entry()]),
    })
    const user = userEvent.setup()
    renderTab()
    expect(await screen.findByText('The calendar is unavailable')).toBeTruthy()
    fail = false
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('FOMC meeting')).toBeTruthy()
  })
})
