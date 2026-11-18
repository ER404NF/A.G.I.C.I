import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { createAppQueryClient } from '../../../app/create-app'
import { mockApi, type ApiCall } from '../../../test/mock-api'
import { EventCard } from './event-card'
import { PriceResponse } from './price-response'

const EVENT = 'e1'
const INSTRUMENT = 'i1'
const PATH = `GET /api/v1/events/${EVENT}/price-outcomes`

function reading(value: number | null, reason: string | null = null) {
  return { value, reason }
}

function outcomes(over: Record<string, unknown> = {}) {
  return {
    event_id: EVENT,
    instrument_id: INSTRUMENT,
    timeframe_seconds: 60,
    anchor: '2026-10-19T12:00:00Z',
    event_is_linked_to_instrument: true,
    source: { provider_id: 'alpaca', feed_id: 'iex', quality: 'FREE_EXCHANGE_LIMITED' },
    unavailable_reason: null,
    bars_used: 120,
    bars_truncated: false,
    entry: { start: '2026-10-19T12:00:00Z', price: '100.0', delay_seconds: 0 },
    entry_reason: null,
    horizons: [
      { label: '+1m', seconds: 60, result: reading(0.001), price_at: '2026-10-19T12:01:00Z' },
      { label: '+5m', seconds: 300, result: reading(-0.0125), price_at: '2026-10-19T12:05:00Z' },
      { label: '+15m', seconds: 900, result: reading(0), price_at: '2026-10-19T12:15:00Z' },
      { label: '+1h', seconds: 3600, result: reading(null, 'GAP_AT_HORIZON'), price_at: null },
      { label: '+1d', seconds: 86400, result: reading(null, 'GAP_AT_HORIZON'), price_at: null },
    ],
    excursion: {
      window_seconds: 86400,
      max_favorable: reading(0.034),
      max_adverse: reading(-0.021),
      bars: 120,
      covered_seconds: 7200,
      complete: false,
    },
    volume_response: {
      ratio: reading(5),
      event_value: 3000,
      baseline_value: 600,
      baseline_windows: 24,
    },
    volatility_response: {
      ratio: reading(null, 'NO_BASELINE'),
      event_value: 0.002,
      baseline_value: null,
      baseline_windows: 2,
    },
    definitions: [
      'Entry is the open of the first bar after the event.',
      'These are not a forecast.',
    ],
    ...over,
  }
}

function renderResponse() {
  return render(
    <QueryClientProvider client={createAppQueryClient()}>
      <PriceResponse eventId={EVENT} instrumentId={INSTRUMENT} />
    </QueryClientProvider>,
  )
}

function queries(calls: ApiCall[]): URLSearchParams[] {
  return calls
    .filter((c) => c.path === `/api/v1/events/${EVENT}/price-outcomes`)
    .map((c) => new URL(c.request.url).searchParams)
}

async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByText('How price responded'))
}

describe('how price responded', () => {
  it('asks for nothing until it is opened, then for this event on this instrument', async () => {
    const calls = mockApi({ [PATH]: { status: 200, body: outcomes() } })
    const user = userEvent.setup()
    renderResponse()
    expect(queries(calls)).toHaveLength(0)
    expect(screen.queryByLabelText('Bars')).toBeNull() // nothing is drawn, or waited for, yet
    expect(screen.queryByText('Measuring…')).toBeNull()
    await open(user)
    const entry = await screen.findByText(/Measured from the open of the first bar/)
    expect(entry.textContent).not.toContain('after it was known') // it began the moment it was known
    const [query] = queries(calls)
    expect(query?.get('instrument_id')).toBe(INSTRUMENT)
    expect(query?.get('timeframe_seconds')).toBe('3600')
  })

  it('shows each span as a signed percentage, a zero as zero, and a gap as why it is missing', async () => {
    mockApi({ [PATH]: { status: 200, body: outcomes() } })
    const user = userEvent.setup()
    renderResponse()
    await open(user)
    const table = await screen.findByRole('table', {
      name: 'Price change after the event, by span',
    })
    const rows = Object.fromEntries(
      within(table)
        .getAllByRole('row')
        .map((row) => [
          within(row).getByRole('rowheader').textContent,
          within(row).getByRole('cell').textContent,
        ]),
    )
    expect(rows['+1m']).toBe('+0.10%')
    expect(rows['+5m']).toBe('-1.25%')
    expect(rows['+15m']).toBe('0.00%')
    expect(rows['+1h']).toBe(
      'not measured: no bar near that time (a gap, or it has not happened yet)',
    )
    expect(rows['+1d']).toContain('not measured')
  })

  it('says what the highest and lowest prices were, and that the answer is partial when it is', async () => {
    mockApi({ [PATH]: { status: 200, body: outcomes() } })
    const user = userEvent.setup()
    renderResponse()
    await open(user)
    const text = (await screen.findByText(/Over the next 24 hours/)).textContent ?? ''
    expect(text).toContain('highest price reached was +3.40% and the lowest -2.10%')
    expect(text).toContain('cover 2.0 h of the 24 hours, so this is partial')
  })

  it('says volume and movement as multiples of the usual hour, and why one cannot be said', async () => {
    mockApi({ [PATH]: { status: 200, body: outcomes() } })
    const user = userEvent.setup()
    renderResponse()
    await open(user)
    const text = (await screen.findByText(/Volume in the hour after entry/)).textContent ?? ''
    expect(text).toContain('5.0× the usual hour')
    expect(text).toContain('not measured: too few earlier hours with bars to compare with')
  })

  it('says how late the entry was when the market was closed when the news came', async () => {
    mockApi({
      [PATH]: {
        status: 200,
        body: outcomes({
          entry: { start: '2026-10-22T12:00:00Z', price: '101.5', delay_seconds: 259200 },
        }),
      },
    })
    const user = userEvent.setup()
    renderResponse()
    await open(user)
    const text = (await screen.findByText(/Measured from the open of the first bar/)).textContent
    expect(text).toContain('2026-10-22 12:00:00 UTC, at 101.5 (3.0 days after it was known)')
  })

  it('asks again for other bars when they are chosen', async () => {
    const calls = mockApi({ [PATH]: { status: 200, body: outcomes() } })
    const user = userEvent.setup()
    renderResponse()
    await open(user)
    await screen.findByText(/Measured from the open/)
    await user.selectOptions(screen.getByLabelText('Bars'), '300')
    await waitFor(() => expect(queries(calls).at(-1)?.get('timeframe_seconds')).toBe('300'))
  })

  it('says there is no price data, and why, instead of a table of blanks', async () => {
    mockApi({
      [PATH]: {
        status: 200,
        body: outcomes({
          source: null,
          unavailable_reason: 'no 60s bars from alpaca are stored for this instrument yet',
          entry: null,
          entry_reason: 'NO_BAR_AFTER_EVENT',
        }),
      },
    })
    const user = userEvent.setup()
    renderResponse()
    await open(user)
    expect(
      await screen.findByText(/No price data to measure from: no 60s bars from alpaca/),
    ).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('says when no bar follows the event', async () => {
    mockApi({
      [PATH]: { status: 200, body: outcomes({ entry: null, entry_reason: 'NO_BAR_AFTER_EVENT' }) },
    })
    const user = userEvent.setup()
    renderResponse()
    await open(user)
    expect(await screen.findByText(/No bar starts after this app knew of the event/)).toBeTruthy()
  })

  it('says when the bars were cut short and when the event is not about this instrument', async () => {
    mockApi({
      [PATH]: {
        status: 200,
        body: outcomes({ bars_truncated: true, event_is_linked_to_instrument: false }),
      },
    })
    const user = userEvent.setup()
    renderResponse()
    await open(user)
    expect(await screen.findByText(/more bars than one request returns/)).toBeTruthy()
    expect(
      screen.getByText(/not tied to this instrument; the price is shown for comparison only/),
    ).toBeTruthy()
  })

  it('states that these are not a forecast, in the definitions it carries', async () => {
    mockApi({ [PATH]: { status: 200, body: outcomes() } })
    const user = userEvent.setup()
    renderResponse()
    await open(user)
    await user.click(await screen.findByText('How this is measured'))
    expect(screen.getByText('These are not a forecast.')).toBeTruthy()
  })

  it('offers another try when it cannot be loaded', async () => {
    let fail = true
    mockApi({
      [PATH]: () =>
        fail
          ? { status: 500, body: { error: { code: 'INTERNAL', message: 'x' } } }
          : { status: 200, body: outcomes() },
    })
    const user = userEvent.setup()
    renderResponse()
    await open(user)
    expect(await screen.findByText(/could not be loaded/)).toBeTruthy()
    fail = false
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText(/Measured from the open/)).toBeTruthy()
  })
})

describe('where it appears', () => {
  const event = {
    event_id: EVENT,
    event_type: 'EARNINGS',
    event_time: null,
    first_public_observed_at: '2026-10-19T12:00:00Z',
    confidence: 'REPORTED',
    status: 'ACTIVE',
    headline: 'Acme reports',
    source_name: 'Acme',
    source_url: null,
    source_status: 'ACTIVE',
    primary_source_news_id: null,
    classification_rule: null,
    taxonomy_version: '1',
    source_count: 1,
    entities: [],
    scope: null,
  }

  it('is on a card shown for one instrument and not on a card with no instrument', () => {
    const { rerender } = render(
      <QueryClientProvider client={createAppQueryClient()}>
        <ul>
          <EventCard event={event} />
        </ul>
      </QueryClientProvider>,
    )
    expect(screen.queryByText('How price responded')).toBeNull()
    rerender(
      <QueryClientProvider client={createAppQueryClient()}>
        <ul>
          <EventCard event={event} instrumentId={INSTRUMENT} />
        </ul>
      </QueryClientProvider>,
    )
    expect(screen.getByText('How price responded')).toBeTruthy()
  })
})
