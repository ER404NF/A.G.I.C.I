import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { createAppQueryClient } from '../../../app/create-app'
import { mockApi, type ApiCall } from '../../../test/mock-api'
import { MacroReleases } from './macro-releases'

const SERIES = 'GET /api/v1/macro-series'
const RELEASES = 'GET /api/v1/macro-releases'

function value(over: Record<string, unknown> = {}) {
  return {
    value: '3.1',
    period: '2026-09',
    release_time: '2026-10-14T12:30:00Z',
    observed_at: '2026-10-14T12:33:00Z',
    source_name: 'US Bureau of Labor Statistics',
    source_url: 'https://www.bls.gov/news.release/cpi.nr0.htm',
    news_id: null,
    origin: 'PERSON',
    ...over,
  }
}

function release(over: Record<string, unknown> = {}) {
  return {
    series_key: 'us.cpi.yoy',
    release_period: '2026-09',
    release_time: '2026-10-14T12:30:00Z',
    unit: 'PERCENT',
    seasonal_adjustment: 'SA',
    actual: value(),
    previous: value({ value: '2.9', period: '2026-08' }),
    revised_previous: null,
    consensus: value({
      value: '3',
      source_name: 'A consensus provider',
      source_url: null,
      release_time: '2026-10-13T12:00:00Z',
      observed_at: '2026-10-14T10:00:00Z',
    }),
    surprise: { value: '0.1', reason: null },
    standardized: { value: null, reason: 'TOO_LITTLE_HISTORY', history: 3 },
    ...over,
  }
}

function releases(list: unknown[], key = 'us.cpi.yoy') {
  return { status: 200, body: { series_key: key, releases: list, as_of: null, note: 'x' } }
}

function renderTab() {
  return render(
    <QueryClientProvider client={createAppQueryClient()}>
      <MacroReleases />
    </QueryClientProvider>,
  )
}

function asked(calls: ApiCall[]): string[] {
  return calls
    .filter((c) => c.path === '/api/v1/macro-releases')
    .map((c) => new URL(c.request.url).searchParams.get('series_key') ?? '')
}

async function card(): Promise<HTMLElement> {
  const list = await screen.findByRole('list', { name: /^Releases of/ })
  return within(list).getAllByRole('listitem')[0] as HTMLElement
}

describe('the macro tab', () => {
  it('says that nothing is recorded, and that nothing is fetched or estimated', async () => {
    mockApi({ [SERIES]: { status: 200, body: { series: [] } } })
    renderTab()
    expect(await screen.findByText('No macro values are recorded')).toBeTruthy()
    expect(
      screen.getByText(/does not collect economic figures by itself. Nothing is estimated/),
    ).toBeTruthy()
    expect(screen.queryByRole('combobox')).toBeNull()
  })

  it('shows the first series with its numbers, the surprise with its sign and where each came from', async () => {
    const calls = mockApi({
      [SERIES]: { status: 200, body: { series: ['us.cpi.yoy', 'us.payrolls'] } },
      [RELEASES]: releases([release()]),
    })
    renderTab()
    const first = await card()
    expect(asked(calls)).toEqual(['us.cpi.yoy'])
    const request = calls.find((c) => c.path === '/api/v1/macro-releases')?.request
    expect(new URL(request?.url ?? 'http://x').searchParams.get('limit')).toBe('36')
    expect(first.textContent).toContain('2026-09')
    expect(first.textContent).toContain('released 2026-10-14 12:30:00 UTC')
    expect(first.textContent).toContain('seasonally adjusted')
    expect(first.textContent).toContain('Actual3.1%')
    expect(first.textContent).toContain('Previous2.9%')
    expect(first.textContent).toContain('Revised previousnot recorded')
    expect(first.textContent).toContain('Consensus3%')
    expect(first.textContent).toContain('Surprise +0.1% (actual minus consensus)')
    expect(first.textContent).toContain(
      'Consensus from A consensus provider, taken 2026-10-13 12:00:00 UTC, written down here 2026-10-14 10:00:00 UTC',
    )
    expect(first.textContent).toContain(
      'Actual from US Bureau of Labor Statistics, written down here 2026-10-14 12:33:00 UTC',
    )
    const link = within(first).getByRole('link', { name: 'the release' })
    expect(link.getAttribute('href')).toBe('https://www.bls.gov/news.release/cpi.nr0.htm')
    expect(link.getAttribute('target')).toBe('_blank')
    expect(link.getAttribute('rel')).toBe('noopener noreferrer')
  })

  it('shows a miss without a plus and an exact hit as a plain zero', async () => {
    mockApi({
      [SERIES]: { status: 200, body: { series: ['us.cpi.yoy'] } },
      [RELEASES]: releases([
        release({ surprise: { value: '-0.3', reason: null } }),
        release({ release_period: '2026-08', surprise: { value: '0', reason: null } }),
      ]),
    })
    renderTab()
    const list = await screen.findByRole('list', { name: /^Releases of/ })
    const [miss, hit] = within(list).getAllByRole('listitem')
    expect(miss?.textContent).toContain('Surprise -0.3% (')
    expect(hit?.textContent).toContain('Surprise 0% (')
    expect(hit?.textContent).not.toContain('+0')
  })

  it('gives the reason in place of a surprise it cannot say, and never a zero', async () => {
    mockApi({
      [SERIES]: { status: 200, body: { series: ['us.cpi.yoy'] } },
      [RELEASES]: releases([
        release({
          consensus: null,
          surprise: { value: null, reason: 'NO_CONSENSUS' },
          standardized: { value: null, reason: 'NO_SURPRISE', history: 0 },
        }),
      ]),
    })
    renderTab()
    const first = await card()
    expect(first.textContent).toContain('Consensusnot recorded')
    expect(first.textContent).toContain('No surprise: no consensus is on record.')
    expect(first.textContent).toContain(
      'No standardized surprise: there is no surprise to standardize.',
    )
    expect(first.textContent).not.toMatch(/Surprise [+-]?0/)
  })

  it.each([
    ['NO_ACTUAL', 'there is no actual'],
    ['UNIT_MISMATCH', 'the consensus is in another unit'],
    ['ADJUSTMENT_MISMATCH', 'the consensus has another seasonal adjustment'],
    ['ADJUSTMENT_UNKNOWN', 'the seasonal adjustment of one of them is not stated'],
    ['CONSENSUS_AFTER_RELEASE', 'the consensus was written down only after the release'],
  ])('says why when the reason is %s', async (reason, words) => {
    mockApi({
      [SERIES]: { status: 200, body: { series: ['us.cpi.yoy'] } },
      [RELEASES]: releases([release({ surprise: { value: null, reason } })]),
    })
    renderTab()
    expect((await card()).textContent).toContain(`No surprise: ${words}.`)
  })

  it('counts the earlier surprises against the number needed, and a series that never varied says so', async () => {
    mockApi({
      [SERIES]: { status: 200, body: { series: ['us.cpi.yoy'] } },
      [RELEASES]: releases([
        release({ standardized: { value: null, reason: 'TOO_LITTLE_HISTORY', history: 1 } }),
        release({
          release_period: '2026-10',
          standardized: { value: null, reason: 'TOO_LITTLE_HISTORY', history: 0 },
        }),
        release({
          release_period: '2026-08',
          standardized: { value: null, reason: 'TOO_LITTLE_HISTORY', history: 3 },
        }),
        release({
          release_period: '2026-07',
          standardized: { value: null, reason: 'ZERO_DISPERSION', history: 9 },
        }),
        release({
          release_period: '2026-06',
          standardized: { value: '0.9354', reason: null, history: 9 },
        }),
      ]),
    })
    renderTab()
    const list = await screen.findByRole('list', { name: /^Releases of/ })
    const rows = within(list).getAllByRole('listitem')
    expect(rows[0]?.textContent).toContain('only 1 earlier surprise of the 8 needed')
    expect(rows[1]?.textContent).toContain('there are no earlier surprises yet (8 are needed)')
    expect(rows[2]?.textContent).toContain('only 3 earlier surprises of the 8 needed')
    expect(rows[3]?.textContent).toContain('the earlier surprises never varied')
    expect(rows[4]?.textContent).toContain('Standardized +0.9354 against 9 earlier surprises.')
  })

  it.each([
    ['PERCENT', '3.1%'],
    ['PERCENTAGE_POINTS', '3.1 pp'],
    ['BASIS_POINTS', '3.1 bp'],
    ['INDEX_POINTS', '3.1 index points'],
    ['COUNT', '3.1'],
    ['THOUSANDS', '3.1 thousand'],
    ['MILLIONS', '3.1 million'],
    ['BILLIONS', '3.1 billion'],
    ['CURRENCY_USD', '3.1 USD'],
    ['CURRENCY_EUR', '3.1 EUR'],
    ['CURRENCY_TRY', '3.1 TRY'],
    ['A_NEW_UNIT', '3.1 A_NEW_UNIT'],
  ])('writes a number in %s as %s', async (unit, written) => {
    mockApi({
      [SERIES]: { status: 200, body: { series: ['us.cpi.yoy'] } },
      [RELEASES]: releases([release({ unit })]),
    })
    renderTab()
    const first = await card()
    expect(first.textContent).toContain(`Actual${written}Previous`)
    expect(first.textContent).toContain(`Surprise +0.1${written.slice(3)} (actual`)
  })

  it.each([
    ['SA', 'seasonally adjusted'],
    ['NSA', 'not seasonally adjusted'],
    ['NOT_APPLICABLE', 'no seasonal adjustment applies'],
    ['UNKNOWN', 'seasonal adjustment not stated'],
    ['SOMETHING_ELSE', 'SOMETHING_ELSE'],
  ])('says what %s means for the adjustment', async (adjustment, words) => {
    mockApi({
      [SERIES]: { status: 200, body: { series: ['us.cpi.yoy'] } },
      [RELEASES]: releases([release({ seasonal_adjustment: adjustment })]),
    })
    renderTab()
    expect((await card()).textContent).toContain(words)
  })

  it('shows a revised previous and keeps it apart from the previous', async () => {
    mockApi({
      [SERIES]: { status: 200, body: { series: ['us.cpi.yoy'] } },
      [RELEASES]: releases([
        release({ revised_previous: value({ value: '3.0', period: '2026-08' }) }),
      ]),
    })
    renderTab()
    const first = await card()
    expect(first.textContent).toContain('Previous2.9%')
    expect(first.textContent).toContain('Revised previous3.0%')
  })

  it('asks for the series that was chosen', async () => {
    const calls = mockApi({
      [SERIES]: { status: 200, body: { series: ['eu.hicp.yoy', 'us.cpi.yoy'] } },
      [RELEASES]: (request) => {
        const key = new URL(request.url).searchParams.get('series_key') ?? ''
        return releases([release({ series_key: key, release_period: key })], key)
      },
    })
    const user = userEvent.setup()
    renderTab()
    await screen.findByRole('list', { name: 'Releases of eu.hicp.yoy, newest first' })
    await user.selectOptions(screen.getByLabelText('Series'), 'us.cpi.yoy')
    await screen.findByRole('list', { name: 'Releases of us.cpi.yoy, newest first' })
    expect(asked(calls)).toEqual(['eu.hicp.yoy', 'us.cpi.yoy'])
  })

  it('keeps each release apart even when their numbers are the same', async () => {
    const complaints = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    mockApi({
      [SERIES]: { status: 200, body: { series: ['us.cpi.yoy'] } },
      [RELEASES]: releases([
        release({ release_period: '2026-09' }),
        release({ release_period: '2026-08' }),
        release({ release_period: '2026-07' }),
      ]),
    })
    renderTab()
    const list = await screen.findByRole('list', { name: /^Releases of/ })
    expect(within(list).getAllByRole('listitem')).toHaveLength(3)
    expect(complaints).not.toHaveBeenCalled() // no duplicate-key warning from React
    complaints.mockRestore()
  })

  it('falls back to the first series when the chosen one is no longer there', async () => {
    mockApi({
      [SERIES]: { status: 200, body: { series: ['eu.hicp.yoy', 'us.cpi.yoy'] } },
      [RELEASES]: (request) => {
        const key = new URL(request.url).searchParams.get('series_key') ?? ''
        return releases([release({ series_key: key })], key)
      },
    })
    const client = createAppQueryClient()
    const user = userEvent.setup()
    render(
      <QueryClientProvider client={client}>
        <MacroReleases />
      </QueryClientProvider>,
    )
    await screen.findByRole('list', { name: 'Releases of eu.hicp.yoy, newest first' })
    await user.selectOptions(screen.getByLabelText('Series'), 'us.cpi.yoy')
    await screen.findByRole('list', { name: 'Releases of us.cpi.yoy, newest first' })
    mockApi({
      [SERIES]: { status: 200, body: { series: ['eu.hicp.yoy'] } },
      [RELEASES]: releases([release()], 'eu.hicp.yoy'),
    })
    await client.invalidateQueries({ queryKey: ['macro', 'series'] })
    await screen.findByRole('list', { name: 'Releases of eu.hicp.yoy, newest first' })
    expect((screen.getByLabelText('Series') as HTMLSelectElement).value).toBe('eu.hicp.yoy')
  })

  it('says a series with only a consensus has no release yet', async () => {
    mockApi({
      [SERIES]: { status: 200, body: { series: ['us.cpi.yoy'] } },
      [RELEASES]: releases([]),
    })
    renderTab()
    expect(await screen.findByText(/no release with an actual recorded yet/)).toBeTruthy()
  })

  it('links the release only when it is a plain https page', async () => {
    mockApi({
      [SERIES]: { status: 200, body: { series: ['us.cpi.yoy'] } },
      [RELEASES]: releases([release({ actual: value({ source_url: 'javascript:alert(1)' }) })]),
    })
    renderTab()
    const first = await card()
    expect(within(first).queryByRole('link')).toBeNull()
    expect(first.textContent).not.toContain('the release') // not even the words of a link
  })

  it('offers another try when the series cannot be loaded, and when a series cannot', async () => {
    const down = { status: 500, body: { error: { code: 'INTERNAL_ERROR', message: 'x' } } }
    mockApi({ [SERIES]: down })
    const user = userEvent.setup()
    renderTab()
    expect(await screen.findByText('Macro releases are unavailable')).toBeTruthy()
    mockApi({
      [SERIES]: { status: 200, body: { series: ['us.cpi.yoy'] } },
      [RELEASES]: down,
    })
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('The releases are unavailable')).toBeTruthy()
    mockApi({
      [SERIES]: { status: 200, body: { series: ['us.cpi.yoy'] } },
      [RELEASES]: releases([release()]),
    })
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect((await card()).textContent).toContain('2026-09')
  })
})
