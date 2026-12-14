import { QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { createAppQueryClient } from '../../../app/create-app'
import { mockApi, type ApiCall } from '../../../test/mock-api'
import { FundamentalsPanel, type PanelIssuer } from './fundamentals-panel'

const ISSUER: PanelIssuer = {
  issuer_id: 'iss-1',
  legal_name: 'Contoso Ltd.',
  identifiers: [{ id_type: 'SEC_CIK', value: '0000789019' }],
}

function renderPanel(issuers: PanelIssuer[] = [ISSUER], entry = '/') {
  return render(
    <QueryClientProvider client={createAppQueryClient()}>
      <MemoryRouter initialEntries={[entry]}>
        <FundamentalsPanel issuers={issuers} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function point(over: Record<string, unknown> = {}) {
  return {
    metric: 'revenue',
    value: '95359000000',
    unit: 'USD',
    origin: 'REPORTED',
    status: 'NORMALIZED',
    period_start: '2026-01-01',
    period_end: '2026-03-31',
    instant_date: null,
    period_semantics: 'QUARTER_ONLY',
    flags: [],
    formula: null,
    knowledge_start: '2026-05-05T20:00:30Z',
    knowledge_end: null,
    confirmed_by: [],
    source_fact_ids: ['fact-1'],
    source: {
      regulator: 'SEC',
      filing_id: 'fil-1',
      accession: '0000789019-26-000005',
      form: '10-Q',
      concept: 'us-gaap:Revenues',
      source_fact_id: 'fact-1',
      url: 'https://www.sec.gov/Archives/edgar/data/789019/q1.htm',
    },
    ...over,
  }
}

function fundamentals(metrics: Record<string, unknown[]>, period: string | null = 'quarterly') {
  return {
    status: 200,
    body: {
      issuer_id: 'iss-1',
      knowledge_mode: 'latest',
      as_of: null,
      period,
      currency: 'reported',
      metrics,
      note: '',
    },
  }
}

const FILING = {
  filing_id: 'fil-1',
  issuer_id: 'iss-1',
  source: 'SEC',
  accession: '0000789019-26-000005',
  form_type: '10-Q',
  is_amendment: false,
  in_v1_scope: true,
  filed_date: '2026-05-05',
  accepted_at: '2026-05-05T20:00:00Z',
  first_observed_at: '2026-05-05T20:00:30Z',
  knowledge_start: '2026-05-05T20:00:30Z',
  report_period_start: '2026-01-01',
  report_period_end: '2026-03-31',
  fiscal_year: null,
  fiscal_period: null,
  consolidation_scope: null,
  primary_document: 'q1.htm',
  primary_document_url: 'https://www.sec.gov/Archives/edgar/data/789019/q1.htm',
  items: null,
  is_xbrl: true,
  is_inline_xbrl: true,
  amendment_of: null,
  parse_status: null,
}

function queryOf(calls: ApiCall[], path: string): URLSearchParams[] {
  return calls.filter((c) => c.path === path).map((c) => new URL(c.request.url).searchParams)
}

describe('overview', () => {
  it('opens a dated link, changes snapshots, and clears to latest', async () => {
    const path = '/api/v1/issuers/iss-1/fundamentals'
    const calls = mockApi({
      ['GET ' + path]: (request) =>
        new URL(request.url).searchParams.get('as_of')?.startsWith('2026-05-04')
          ? fundamentals({})
          : fundamentals({ revenue: [point()] }),
    })
    renderPanel([ISSUER], '/?as_of=2026-05-05')
    await screen.findByRole('button', { name: /^Revenue,/ })
    const field = screen.getByLabelText('As of (end of day UTC)')
    fireEvent.change(field, { target: { value: '2026-05-04' } })
    expect(screen.queryByRole('button', { name: /^Revenue,/ })).toBeNull()
    await screen.findByText(/No fundamentals.*2026-05-04 UTC/)
    await userEvent.click(screen.getByRole('button', { name: 'Clear date' }))
    await screen.findByRole('button', { name: /^Revenue,/ })
    expect(queryOf(calls, path).map((q) => q.get('as_of'))).toEqual([
      '2026-05-05T23:59:59.999999Z',
      '2026-05-04T23:59:59.999999Z',
      null,
    ])
  })

  it('keeps later confirmations out of historical provenance', async () => {
    mockApi({
      'GET /api/v1/issuers/iss-1/fundamentals': fundamentals({
        revenue: [point({ confirmed_by: ['later-filing'] })],
      }),
      'GET /api/v1/filings/fil-1': { status: 200, body: FILING },
    })
    renderPanel([ISSUER], '/?as_of=2026-05-05')
    await userEvent.click(await screen.findByRole('button', { name: /^Revenue,/ }))
    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(screen.queryByText(/repeated unchanged/)).toBeNull()
  })

  it('keeps an invalid shared date from silently loading latest', () => {
    const calls = mockApi({})
    renderPanel([ISSUER], '/?as_of=2025-02-29')
    expect(screen.getByRole('alert').textContent).toContain('Invalid as-of date')
    expect(calls).toHaveLength(0)
  })

  it('asks for the quarterly view and shows each value as a button into its provenance', async () => {
    const calls = mockApi({
      'GET /api/v1/issuers/iss-1/fundamentals': fundamentals({
        revenue: [point()],
        total_assets: [
          point({
            metric: 'total_assets',
            value: '364980000000',
            period_start: null,
            period_end: null,
            instant_date: '2026-03-31',
            period_semantics: 'INSTANT',
          }),
        ],
      }),
    })
    renderPanel()
    const revenue = await screen.findByRole('button', { name: /^Revenue, 2026-03-31: \$95\.36B/ })
    expect(revenue).toBeTruthy()
    expect(
      screen.getByRole('button', { name: /^Total assets, 2026-03-31: \$364\.98B/ }),
    ).toBeTruthy()
    const [query] = queryOf(calls, '/api/v1/issuers/iss-1/fundamentals')
    expect(query?.get('period')).toBe('quarterly')
    // grouped like a statement
    expect(screen.getByText('Income statement')).toBeTruthy()
    expect(screen.getByText('Balance sheet')).toBeTruthy()
  })

  it('opens where a value came from, with the exact stored value, and gets the filing time lazily', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /api/v1/issuers/iss-1/fundamentals': fundamentals({ revenue: [point()] }),
      'GET /api/v1/filings/fil-1': { status: 200, body: FILING },
    })
    renderPanel()
    const trigger = await screen.findByRole('button', { name: /^Revenue, 2026-03-31/ })
    expect(calls.some((c) => c.path === '/api/v1/filings/fil-1')).toBe(false) // not before asked
    await user.click(trigger)

    const dialog = await screen.findByRole('dialog', {
      name: /Revenue, 2026-03-31 — where this came from/,
    })
    const text = dialog.textContent ?? ''
    expect(text).toContain('95359000000') // the exact value, not the compact one
    expect(text).toContain('Reported by the company')
    expect(text).toContain('us-gaap:Revenues')
    expect(text).toContain('0000789019-26-000005')
    expect(text).toContain('10-Q')
    expect(text).toContain('2026-01-01 to 2026-03-31')
    await waitFor(() => expect(dialog.textContent).toContain('2026-05-05 20:00:00 UTC'))
    const link = within(dialog).getByRole('link', { name: 'Open the filing' })
    expect(link.getAttribute('href')).toBe('https://www.sec.gov/Archives/edgar/data/789019/q1.htm')
    expect(link.getAttribute('rel')).toBe('noopener noreferrer')
    expect(link.getAttribute('target')).toBe('_blank')
  })

  it('returns focus to the value it opened from when it closes', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/v1/issuers/iss-1/fundamentals': fundamentals({ revenue: [point()] }),
      'GET /api/v1/filings/fil-1': { status: 200, body: FILING },
    })
    renderPanel()
    const trigger = await screen.findByRole('button', { name: /^Revenue, 2026-03-31/ })
    await user.click(trigger)
    await screen.findByRole('dialog')
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(document.activeElement).toBe(trigger)
  })

  it('never renders a hostile source URL as a link', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/v1/issuers/iss-1/fundamentals': fundamentals({
        revenue: [point({ source: { ...point().source, url: 'javascript:alert(1)' } })],
      }),
      'GET /api/v1/filings/fil-1': { status: 200, body: FILING },
    })
    renderPanel()
    await user.click(await screen.findByRole('button', { name: /^Revenue, 2026-03-31/ }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).queryByRole('link')).toBeNull()
    expect(dialog.textContent).toContain('no link available')
  })

  it('says a value was derived here and how, never "reported"', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/v1/issuers/iss-1/fundamentals': fundamentals({
        revenue: [
          point({
            origin: 'DERIVED',
            value: '110',
            formula: 'YTD_2Q - Q1',
            flags: ['DERIVED_QUARTER'],
            status: 'DERIVED',
            source_fact_ids: ['a', 'b'],
            source: { ...point().source, concept: null, source_fact_id: null },
          }),
        ],
      }),
      'GET /api/v1/filings/fil-1': { status: 200, body: FILING },
    })
    renderPanel()
    const trigger = await screen.findByRole('button', { name: /derived\. Show where/ })
    await user.click(trigger)
    const dialog = await screen.findByRole('dialog')
    expect(dialog.textContent).toContain('Derived here, not reported by the company (YTD_2Q - Q1)')
    expect(dialog.textContent).toContain('built from 2 inputs')
    expect(dialog.textContent).toContain('DERIVED_QUARTER')
    expect(dialog.textContent).not.toContain('Reported by the company')
  })

  it('shows a gap as a dash, not a zero', async () => {
    mockApi({
      'GET /api/v1/issuers/iss-1/fundamentals': fundamentals({
        revenue: [point(), point({ period_end: '2025-12-31', value: '1' })],
        net_income: [point({ metric: 'net_income', value: '5' })],
      }),
    })
    renderPanel()
    await screen.findByRole('button', { name: /^Net income, 2026-03-31/ })
    const row = screen.getByRole('row', { name: /Net income/ })
    expect(within(row).getByLabelText('no value').textContent).toBe('—')
  })

  it('has an honest empty state', async () => {
    mockApi({ 'GET /api/v1/issuers/iss-1/fundamentals': fundamentals({}) })
    renderPanel()
    expect(await screen.findByText(/Nothing is available for this view/)).toBeTruthy()
  })

  it('reports a failure and retries', async () => {
    const user = userEvent.setup()
    let attempts = 0
    mockApi({
      'GET /api/v1/issuers/iss-1/fundamentals': () => {
        attempts += 1
        return attempts === 1
          ? { status: 500, body: { error: { code: 'INTERNAL_ERROR', message: 'x' } } }
          : fundamentals({ revenue: [point()] })
      },
    })
    renderPanel()
    await user.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('button', { name: /^Revenue, 2026-03-31/ })).toBeTruthy()
  })
})

describe('period selector', () => {
  it('switches to annual and to TTM, which says why a window is withheld', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /api/v1/issuers/iss-1/fundamentals': (request) => {
        const period = new URL(request.url).searchParams.get('period')
        if (period === 'ttm') {
          return fundamentals(
            {
              revenue: [
                {
                  metric: 'ttm_revenue',
                  status: 'UNAVAILABLE',
                  origin: 'DERIVED',
                  value: null,
                  unit: null,
                  reason: 'MISSING_QUARTER',
                  quarter_end: '2025-12-31',
                  period_start: null,
                  period_end: null,
                  flags: [],
                  formula: 'Q0 + Q-1 + Q-2 + Q-3',
                  formula_version: 'derived-v1',
                  input_fact_ids: ['a', 'b'],
                  calculated_at: '2026-10-18T12:00:00Z',
                  knowledge_start: null,
                },
                {
                  metric: 'ttm_revenue',
                  status: 'COMPUTED',
                  origin: 'DERIVED',
                  value: '500000000',
                  unit: 'USD',
                  reason: null,
                  quarter_end: '2026-03-31',
                  period_start: '2025-04-01',
                  period_end: '2026-03-31',
                  flags: ['INCLUDES_DERIVED_QUARTER'],
                  formula: 'Q0 + Q-1 + Q-2 + Q-3',
                  formula_version: 'derived-v1',
                  input_fact_ids: ['a', 'b', 'c', 'd'],
                  calculated_at: '2026-10-18T12:00:00Z',
                  knowledge_start: '2026-05-05T20:00:30Z',
                },
              ],
            },
            'ttm',
          )
        }
        return fundamentals({ revenue: [point()] }, period)
      },
    })
    renderPanel()
    await screen.findByRole('button', { name: /^Revenue, 2026-03-31/ })

    await user.click(screen.getByRole('radio', { name: 'Annual' }))
    await waitFor(() =>
      expect(
        queryOf(calls, '/api/v1/issuers/iss-1/fundamentals').map((q) => q.get('period')),
      ).toContain('annual'),
    )

    await user.click(screen.getByRole('radio', { name: 'TTM' }))
    const computed = await screen.findByRole('button', {
      name: /^Revenue, 2026-03-31: \$500M, derived/,
    })
    const withheld = screen.getByRole('button', { name: /^Revenue, 2025-12-31: n\/a, derived/ })
    expect(screen.getByText(/computed here, not filed/)).toBeTruthy()

    await user.click(withheld)
    expect((await screen.findByRole('dialog')).textContent).toContain(
      'Unavailable: a quarter is missing',
    )
    await user.keyboard('{Escape}')
    await user.click(computed)
    const dialog = await screen.findByRole('dialog')
    expect(dialog.textContent).toContain('Q0 + Q-1 + Q-2 + Q-3')
    expect(dialog.textContent).toContain('4 normalized quarterly facts')
    expect(dialog.textContent).toContain('INCLUDES_DERIVED_QUARTER')
  })
})

describe('filings', () => {
  const filings = (n: number, total: number) => ({
    status: 200,
    body: {
      issuer_id: 'iss-1',
      total,
      limit: 25,
      offset: 0,
      filings: Array.from({ length: n }, (_, i) => ({
        ...FILING,
        filing_id: `fil-${i}`,
        accession: `acc-${i}`,
        form_type: i === 1 ? '10-K/A' : '10-Q',
        is_amendment: i === 1,
        filed_date: `2026-05-0${i + 1}`,
      })),
    },
  })

  it('lists filings with three different times, filters, and pages', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /api/v1/issuers/iss-1/fundamentals': fundamentals({}),
      'GET /api/v1/issuers/iss-1/filings': filings(2, 40),
    })
    renderPanel()
    await user.click(await screen.findByRole('tab', { name: 'Filings' }))
    expect(await screen.findByText('Showing 2 of 40.')).toBeTruthy()
    expect(screen.getByText('amendment')).toBeTruthy()
    const rows = screen.getAllByRole('row')
    expect(within(rows[1] as HTMLElement).getByText('2026-05-01')).toBeTruthy() // filed
    expect(within(rows[1] as HTMLElement).getByText('2026-05-05 20:00:00 UTC')).toBeTruthy() // accepted
    expect(within(rows[1] as HTMLElement).getByText('2026-03-31')).toBeTruthy() // period end

    await user.selectOptions(screen.getByLabelText('Form'), '10-K')
    await user.selectOptions(screen.getByLabelText('Amendments'), 'only')
    await user.click(await screen.findByRole('button', { name: 'Show more' }))
    await waitFor(() => {
      const last = queryOf(calls, '/api/v1/issuers/iss-1/filings').at(-1)
      expect(last?.get('form')).toBe('10-K')
      expect(last?.get('amendments')).toBe('only')
      expect(last?.get('limit')).toBe('50')
    })
  })

  it('says so when there are none', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/v1/issuers/iss-1/fundamentals': fundamentals({}),
      'GET /api/v1/issuers/iss-1/filings': filings(0, 0),
    })
    renderPanel()
    await user.click(await screen.findByRole('tab', { name: 'Filings' }))
    expect(await screen.findByText(/No filings match/)).toBeTruthy()
  })
})

describe('events', () => {
  it('lists the timeline with a source badge, and says when a time is only first sight', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/v1/issuers/iss-1/fundamentals': fundamentals({}),
      'GET /api/v1/issuers/iss-1/events': {
        status: 200,
        body: {
          issuer_id: 'iss-1',
          knowledge_mode: 'latest',
          as_of: null,
          total: 2,
          limit: 25,
          offset: 0,
          events: [
            {
              event_id: 'e1',
              issuer_id: 'iss-1',
              instrument_id: null,
              source: 'SEC',
              source_event_id: 'acc-1',
              event_type: 'REGULATORY_FILING',
              occurred_at: '2026-05-05T20:00:00Z',
              observed_at: '2026-05-05T20:00:30Z',
              knowledge_start: '2026-05-05T20:00:30Z',
              effective_date: '2026-03-31',
              title: '10-Q filed',
              summary: null,
              source_url: 'https://www.sec.gov/Archives/edgar/data/789019/q1.htm',
              raw_artifact_id: null,
              payload: null,
              parser_version: 'sec-events-1',
              supersedes_event_id: null,
            },
            {
              event_id: 'e2',
              issuer_id: 'iss-1',
              instrument_id: null,
              source: 'SEC',
              source_event_id: 'acc-2',
              event_type: 'REGULATORY_FILING',
              occurred_at: null,
              observed_at: '2026-02-01T00:00:00Z',
              knowledge_start: '2026-02-01T00:00:00Z',
              effective_date: '2026-02-01',
              title: '8-K filed',
              summary: 'Items: 2.02,9.01',
              source_url: 'javascript:alert(1)',
              raw_artifact_id: null,
              payload: { form: '8-K' },
              parser_version: 'sec-events-1',
              supersedes_event_id: null,
            },
          ],
        },
      },
    })
    renderPanel()
    await user.click(await screen.findByRole('tab', { name: 'Events' }))
    const list = await screen.findByRole('list', { name: 'Company events, newest first' })
    const items = within(list).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items[0]?.textContent).toContain('10-Q filed')
    expect(items[0]?.textContent).toContain('Covers period ending 2026-03-31')
    expect(
      within(items[0] as HTMLElement)
        .getByRole('link')
        .getAttribute('href'),
    ).toContain('sec.gov')
    expect(items[1]?.textContent).toContain('(first seen)') // no announcement time: say so
    expect(items[1]?.textContent).toContain('Event date 2026-02-01') // an 8-K has no period
    expect(items[1]?.textContent).not.toContain('Covers period')
    expect(items[1]?.textContent).toContain('Items: 2.02,9.01')
    expect(within(items[1] as HTMLElement).queryByRole('link')).toBeNull() // hostile URL dropped
  })
})

describe('the issuer', () => {
  it('says so when no issuer is linked', () => {
    mockApi({})
    renderPanel([])
    expect(screen.getByText(/No issuer is linked to this instrument/)).toBeTruthy()
  })

  it('lets you pick between issuers and loads the one chosen', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /api/v1/issuers/iss-1/fundamentals': fundamentals({ revenue: [point()] }),
      'GET /api/v1/issuers/iss-2/fundamentals': fundamentals({}),
    })
    renderPanel([ISSUER, { issuer_id: 'iss-2', legal_name: 'Fabrikam Inc.', identifiers: [] }])
    await screen.findByRole('button', { name: /^Revenue/ })
    await user.selectOptions(screen.getByLabelText('Issuer'), 'iss-2')
    expect(await screen.findByText(/Nothing is available for this view/)).toBeTruthy()
    expect(calls.some((c) => c.path === '/api/v1/issuers/iss-2/fundamentals')).toBe(true)
    expect(screen.getByText(/no SEC identifier/)).toBeTruthy()
  })
})
