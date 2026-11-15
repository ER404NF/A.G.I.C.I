import { describe, expect, it } from 'vitest'
import type { DerivedPoint, MetricPoint } from '../../services/fundamentals.service'
import { MAX_COLUMNS, buildOverview, isEmpty } from './overview-model'

function point(over: Partial<MetricPoint> & { metric: string }): MetricPoint {
  return {
    value: '100',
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
    source_fact_ids: ['f1'],
    source: {
      regulator: 'SEC',
      filing_id: 'fil-1',
      accession: '0000789019-26-000005',
      form: '10-Q',
      concept: 'us-gaap:Revenues',
      source_fact_id: 'f1',
      url: 'https://www.sec.gov/x.htm',
    },
    ...over,
  }
}

function instant(metric: string, date: string, value = '5000'): MetricPoint {
  return point({
    metric,
    value,
    period_start: null,
    period_end: null,
    instant_date: date,
    period_semantics: 'INSTANT',
  })
}

function quarter(metric: string, end: string, value: string): MetricPoint {
  return point({ metric, period_end: end, value })
}

describe('buildOverview (values)', () => {
  it('makes one column per period end, newest first, and one row per metric', () => {
    const model = buildOverview({
      mode: 'values',
      metrics: {
        revenue: [quarter('revenue', '2025-12-31', '130'), quarter('revenue', '2026-03-31', '140')],
        net_income: [quarter('net_income', '2026-03-31', '9')],
      },
    })
    expect(model.columns).toEqual(['2026-03-31', '2025-12-31'])
    const income = model.groups[0]
    expect(income?.title).toBe('Income statement')
    expect(income?.rows.map((r) => r.metric)).toEqual(['revenue', 'net_income']) // statement order
    const net = income?.rows.find((r) => r.metric === 'net_income')
    expect(net?.cells[0]?.mode).toBe('value')
    expect(net?.cells[1]).toBeNull() // no value that period: a gap, never a zero
  })

  it('keeps only the newest columns', () => {
    const ends = ['2025-03-31', '2025-06-30', '2025-09-30', '2025-12-31', '2026-03-31']
    const model = buildOverview({
      mode: 'values',
      metrics: { revenue: ends.map((e) => quarter('revenue', e, '1')) },
    })
    expect(model.columns).toHaveLength(MAX_COLUMNS)
    expect(model.columns[0]).toBe('2026-03-31')
    expect(model.columns).not.toContain('2025-03-31')
  })

  it('matches balance-sheet dates onto the duration columns instead of adding its own', () => {
    const model = buildOverview({
      mode: 'values',
      metrics: {
        revenue: [quarter('revenue', '2026-03-31', '140'), quarter('revenue', '2025-12-31', '130')],
        total_assets: [
          instant('total_assets', '2026-03-31', '900'),
          instant('total_assets', '2026-02-15', '800'), // not a period end: no column for it
        ],
      },
    })
    expect(model.columns).toEqual(['2026-03-31', '2025-12-31'])
    const assets = model.groups.find((g) => g.title === 'Balance sheet')?.rows[0]
    expect(assets?.cells.map((c) => (c?.mode === 'value' ? c.point.value : null))).toEqual([
      '900',
      null,
    ])
  })

  it('uses the balance-sheet dates when that is all there is', () => {
    const model = buildOverview({
      mode: 'values',
      metrics: { total_assets: [instant('total_assets', '2026-06-30')] },
    })
    expect(model.columns).toEqual(['2026-06-30'])
  })

  it('prefers a filed value over one derived here for the same date', () => {
    const derived = point({ metric: 'revenue', origin: 'DERIVED', value: '110' })
    const filed = point({ metric: 'revenue', origin: 'REPORTED', value: '111' })
    for (const points of [
      [derived, filed],
      [filed, derived],
    ]) {
      const model = buildOverview({ mode: 'values', metrics: { revenue: points } })
      const cell = model.groups[0]?.rows[0]?.cells[0]
      expect(cell?.mode === 'value' && cell.point.value).toBe('111')
    }
  })

  it('shows a metric it does not know under "Other" and orders groups as a statement', () => {
    const model = buildOverview({
      mode: 'values',
      metrics: {
        mystery: [quarter('mystery', '2026-03-31', '1')],
        diluted_eps: [quarter('diluted_eps', '2026-03-31', '1')],
        revenue: [quarter('revenue', '2026-03-31', '1')],
      },
    })
    expect(model.groups.map((g) => g.title)).toEqual([
      'Income statement',
      'Per share and shares',
      'Other',
    ])
    expect(model.groups[2]?.rows[0]?.label).toBe('Mystery')
  })

  it('is empty when the server has nothing', () => {
    expect(isEmpty(buildOverview({ mode: 'values', metrics: {} }))).toBe(true)
  })
})

function ttm(over: Partial<DerivedPoint>): DerivedPoint {
  return {
    metric: 'ttm_revenue',
    status: 'COMPUTED',
    origin: 'DERIVED',
    value: '500',
    unit: 'USD',
    reason: null,
    quarter_end: '2026-03-31',
    period_start: '2025-04-01',
    period_end: '2026-03-31',
    flags: [],
    formula: 'Q0 + Q-1 + Q-2 + Q-3',
    formula_version: 'derived-v1',
    input_fact_ids: ['a', 'b', 'c', 'd'],
    calculated_at: '2026-10-18T12:00:00Z',
    knowledge_start: '2026-05-05T20:00:30Z',
    ...over,
  }
}

describe('buildOverview (ttm)', () => {
  it('lays out the windows by the quarter they end on, withheld ones included', () => {
    const model = buildOverview({
      mode: 'ttm',
      metrics: {
        revenue: [
          ttm({
            quarter_end: '2025-12-31',
            status: 'UNAVAILABLE',
            value: null,
            reason: 'MISSING_QUARTER',
          }),
          ttm({ quarter_end: '2026-03-31' }),
        ],
      },
    })
    expect(model.columns).toEqual(['2026-03-31', '2025-12-31'])
    const [latest, earlier] = model.groups[0]?.rows[0]?.cells ?? []
    expect(latest?.mode === 'ttm' && latest.point.value).toBe('500')
    expect(earlier?.mode === 'ttm' && earlier.point.reason).toBe('MISSING_QUARTER')
  })
})
