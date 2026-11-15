import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { createAppQueryClient } from '../../../app/create-app'
import { mockApi, type ApiCall } from '../../../test/mock-api'
import type { FilingSummary } from '../../../services/fundamentals.service'
import { defaultPair } from '../compare-model'
import { ComparePanel } from './compare-panel'

function filing(over: Record<string, unknown>): FilingSummary {
  return {
    filing_id: 'f1',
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
    primary_document: null,
    primary_document_url: null,
    items: null,
    is_xbrl: true,
    is_inline_xbrl: true,
    amendment_of: null,
    parse_status: null,
    ...over,
  } as FilingSummary
}

const NEWEST = filing({ filing_id: 'f-new', form_type: '10-Q', filed_date: '2026-05-05' })
const EIGHT_K = filing({
  filing_id: 'f-8k',
  form_type: '8-K',
  filed_date: '2026-03-01',
  report_period_end: null,
})
const OLDER_Q = filing({
  filing_id: 'f-old',
  filed_date: '2026-02-05',
  report_period_end: '2025-12-31',
})

function side(value: string, over: Record<string, unknown> = {}) {
  return {
    value,
    unit: 'USD',
    period_start: '2026-01-01',
    period_end: '2026-03-31',
    instant_date: null,
    period_semantics: 'QUARTER_ONLY',
    origin: 'REPORTED',
    concept: 'us-gaap:Revenues',
    normalized_fact_id: `n-${value}`,
    ...over,
  }
}

function line(over: Record<string, unknown>) {
  return {
    metric: 'revenue',
    change: 'CHANGED',
    current: side('110000000'),
    previous: side('100000000'),
    absolute_change: '10000000',
    percent_change: '10',
    unit_changed: false,
    concept_changed: false,
    custom_standard_changed: false,
    period_length_changed: false,
    flags: [],
    ...over,
  }
}

function diffBody(lines: unknown[], warnings: string[] = []) {
  return {
    status: 200,
    body: {
      mode: 'PERIOD_OVER_PERIOD',
      current: NEWEST,
      previous: OLDER_Q,
      summary: { changed: lines.length, unchanged: 0, added: 0, removed: 0 },
      warnings,
      lines,
      note: 'Canonical values of each filing as that filing carried them.',
    },
  }
}

function filingsBody(filings: FilingSummary[]) {
  return {
    status: 200,
    body: { issuer_id: 'iss-1', total: filings.length, limit: 100, offset: 0, filings },
  }
}

function renderCompare() {
  return render(
    <QueryClientProvider client={createAppQueryClient()}>
      <ComparePanel issuerId="iss-1" />
    </QueryClientProvider>,
  )
}

function diffCalls(calls: ApiCall[]): URLSearchParams[] {
  return calls
    .filter((c) => c.path.endsWith('/diff'))
    .map((c) => new URL(c.request.url).searchParams)
}

describe('defaultPair', () => {
  it('sets the newest filing against the next older one of the same form', () => {
    expect(defaultPair([NEWEST, EIGHT_K, OLDER_Q])).toEqual(['f-new', 'f-old'])
  })

  it('counts an amendment as its base form', () => {
    const amendment = filing({ filing_id: 'f-a', form_type: '10-K/A' })
    const original = filing({ filing_id: 'f-k', form_type: '10-K' })
    expect(defaultPair([amendment, EIGHT_K, original])).toEqual(['f-a', 'f-k'])
  })

  it('falls back to the next older filing of any form, and copes with too few', () => {
    expect(defaultPair([NEWEST, EIGHT_K])).toEqual(['f-new', 'f-8k'])
    expect(defaultPair([NEWEST])).toEqual(['f-new', null])
    expect(defaultPair([])).toEqual([null, null])
  })
})

describe('the Compare tab', () => {
  it('compares the newest filing with the previous one and shows the change and its percentage', async () => {
    const calls = mockApi({
      'GET /api/v1/issuers/iss-1/filings': filingsBody([NEWEST, EIGHT_K, OLDER_Q]),
      'GET /api/v1/filings/f-new/diff': diffBody([line({})]),
    })
    renderCompare()
    const table = await screen.findByRole('table')
    const row = within(table).getByRole('row', { name: /Revenue/ })
    expect(within(row).getByText('$110M')).toBeTruthy() // current
    expect(within(row).getByText('$100M')).toBeTruthy() // previous
    expect(within(row).getByText('+$10M')).toBeTruthy()
    expect(within(row).getByText('+10%')).toBeTruthy()
    expect(row.textContent).toContain('2026-01-01 to 2026-03-31') // the same period: said once
    const [query] = diffCalls(calls)
    expect(query?.get('against')).toBe('f-old')
    expect(query?.get('mode')).toBe('period_over_period')
    expect(screen.getByText(/Canonical values of each filing/)).toBeTruthy()
  })

  it('shows the context that a bare number change would lack', async () => {
    mockApi({
      'GET /api/v1/issuers/iss-1/filings': filingsBody([NEWEST, OLDER_Q]),
      'GET /api/v1/filings/f-new/diff': diffBody(
        [
          line({
            concept_changed: true,
            current: side('110000000', {
              concept: 'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax',
            }),
            previous: side('100000000', { concept: 'us-gaap:Revenues' }),
          }),
          line({
            metric: 'net_income',
            unit_changed: true,
            absolute_change: null,
            percent_change: null,
            current: side('9', { unit: 'EUR' }),
            previous: side('10', { unit: 'USD' }),
            flags: ['UNIT_CHANGED_NO_COMPARISON'],
          }),
          line({
            metric: 'gross_profit',
            change: 'ADDED',
            previous: null,
            absolute_change: null,
            percent_change: null,
          }),
          line({
            metric: 'operating_income',
            change: 'REMOVED',
            current: null,
            absolute_change: null,
            percent_change: null,
          }),
          line({
            metric: 'cost_of_revenue',
            period_length_changed: true,
            custom_standard_changed: true,
          }),
          line({
            metric: 'capital_expenditures',
            current: side('-5000000'),
            previous: side('-4000000'),
            absolute_change: '-1000000',
            percent_change: '-25',
          }),
        ],
        ['A metric changed unit between the filings; it is shown but not compared.'],
      ),
    })
    renderCompare()
    const table = await screen.findByRole('table')
    const text = (name: RegExp) => within(table).getByRole('row', { name }).textContent ?? ''
    expect(text(/Revenue/)).toContain('source concept changed')
    expect(text(/Revenue/)).toContain('RevenueFromContractWithCustomerExcludingAssessedTax')
    const net = within(table).getByRole('row', { name: /Net income/ })
    expect(net.textContent).toContain('unit changed: not compared')
    expect(net.textContent).not.toMatch(/\+\$|\+€/) // a unit change is never shown as a delta
    expect(text(/Gross profit/)).toContain('only in the current filing')
    expect(text(/Operating income/)).toContain('only in the previous filing')
    expect(text(/Cost of revenue/)).toContain('period length differs')
    expect(text(/Cost of revenue/)).toContain('tag moved between standard and custom')
    const capex = within(table).getByRole('row', { name: /Capital expenditures/ })
    expect(within(capex).getByText('-$1M')).toBeTruthy() // a negative change keeps its sign
    expect(within(capex).getByText('-25%')).toBeTruthy()
    const different = within(table).getByRole('row', { name: /Cost of revenue/ })
    expect(different.textContent).toContain('2026-01-01 to 2026-03-31') // same here: both sides match
    expect(screen.getByRole('status').textContent).toContain('changed unit between the filings')
  })

  it('names both periods when the two sides are not the same period', async () => {
    mockApi({
      'GET /api/v1/issuers/iss-1/filings': filingsBody([NEWEST, OLDER_Q]),
      'GET /api/v1/filings/f-new/diff': diffBody([
        line({
          previous: side('100000000', { period_start: '2025-10-01', period_end: '2025-12-31' }),
        }),
      ]),
    })
    renderCompare()
    const row = within(await screen.findByRole('table')).getByRole('row', { name: /Revenue/ })
    expect(row.textContent).toContain('2026-01-01 to 2026-03-31 against 2025-10-01 to 2025-12-31')
  })

  it('re-asks when the comparison or a filing changes, and never compares a filing with itself', async () => {
    const user = userEvent.setup()
    const calls = mockApi({
      'GET /api/v1/issuers/iss-1/filings': filingsBody([NEWEST, EIGHT_K, OLDER_Q]),
      'GET /api/v1/filings/f-new/diff': diffBody([line({})]),
    })
    renderCompare()
    await screen.findByRole('table')
    await user.selectOptions(screen.getByLabelText('Comparison'), 'filing_vs_previous_version')
    await waitFor(() =>
      expect(diffCalls(calls).map((q) => q.get('mode'))).toContain('filing_vs_previous_version'),
    )
    await user.selectOptions(screen.getByLabelText('Compared with'), 'f-8k')
    await waitFor(() => expect(diffCalls(calls).map((q) => q.get('against'))).toContain('f-8k'))

    const before = diffCalls(calls).length
    await user.selectOptions(screen.getByLabelText('Compared with'), 'f-new')
    expect(await screen.findByText('Choose two different filings to compare.')).toBeTruthy()
    expect(diffCalls(calls).length).toBe(before) // no request for a filing against itself
  })

  it('says so when the filings share nothing', async () => {
    mockApi({
      'GET /api/v1/issuers/iss-1/filings': filingsBody([NEWEST, OLDER_Q]),
      'GET /api/v1/filings/f-new/diff': diffBody(
        [],
        ['The two filings have no normalized facts to compare.'],
      ),
    })
    renderCompare()
    expect(await screen.findByText(/nothing to compare/)).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('needs two filings', async () => {
    mockApi({ 'GET /api/v1/issuers/iss-1/filings': filingsBody([NEWEST]) })
    renderCompare()
    expect(await screen.findByText(/needs at least two filings/)).toBeTruthy()
  })

  it("shows the server's reason when a comparison is refused", async () => {
    mockApi({
      'GET /api/v1/issuers/iss-1/filings': filingsBody([NEWEST, OLDER_Q]),
      'GET /api/v1/filings/f-new/diff': {
        status: 422,
        body: {
          error: {
            code: 'VALIDATION_ERROR',
            message: 'amendment_diff needs the current filing to be an amendment, not a 10-Q.',
          },
        },
      },
    })
    renderCompare()
    expect(await screen.findByText('These filings cannot be compared that way')).toBeTruthy()
    expect(screen.getByText(/needs the current filing to be an amendment/)).toBeTruthy()
  })
})
