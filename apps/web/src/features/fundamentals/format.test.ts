import { describe, expect, it } from 'vitest'
import { explainReason, formatDate, formatInstant, formatValue, unitKind } from './format'
import { metricInfo, metricRank } from './metric-info'
import { safeExternalUrl } from './safe-url'

describe('formatValue', () => {
  it('shows a currency compactly with its sign', () => {
    expect(formatValue('95359000000', 'USD')).toBe('$95.36B')
    expect(formatValue('-12400000', 'USD')).toBe('-$12.4M')
    expect(formatValue('0', 'USD')).toBe('$0')
  })

  it('shows a per-share value in full cents, not compacted', () => {
    expect(formatValue('1.5', 'USD/shares')).toBe('$1.50')
    expect(formatValue('-0.07', 'USD/shares')).toBe('-$0.07')
  })

  it('shows share counts and ratios as plain numbers', () => {
    expect(formatValue('15115823000', 'shares')).toBe('15.12B')
    expect(formatValue('1.23456', 'pure')).toBe('1.2346')
  })

  it('falls back to the exact string, never a guess, when it cannot format', () => {
    expect(formatValue('not-a-number', 'USD')).toBe('not-a-number')
    expect(formatValue('12', 'barrels')).toBe('12 barrels')
    expect(formatValue('5', 'ZZZ')).not.toContain('NaN')
  })

  it('classifies the units the server sends', () => {
    expect(['USD', 'EUR', 'USD/shares', 'shares', 'pure', 'barrels'].map(unitKind)).toEqual([
      'currency',
      'currency',
      'per-share',
      'shares',
      'pure',
      'other',
    ])
  })
})

describe('dates', () => {
  it('shows a calendar date exactly as written, with no time-zone shift', () => {
    expect(formatDate('2026-03-31')).toBe('2026-03-31')
    expect(formatDate(null)).toBe('—')
  })

  it('shows an instant in UTC to the second', () => {
    expect(formatInstant('2027-02-20T21:00:30+07:00')).toBe('2027-02-20 14:00:30 UTC')
    expect(formatInstant('2027-02-20T21:00:30Z')).toBe('2027-02-20 21:00:30 UTC')
    expect(formatInstant(null)).toBe('—')
    expect(formatInstant('garbage')).toBe('garbage')
  })
})

describe('explainReason', () => {
  it('says in words why a derived value is withheld', () => {
    expect(explainReason('MISSING_QUARTER')).toBe('a quarter is missing')
    expect(explainReason('FISCAL_CALENDAR_TRANSITION')).toBe('the fiscal calendar changed')
    expect(explainReason('SOMETHING_NEW')).toBe('something new') // an unknown reason is still shown
    expect(explainReason(null)).toBe('unavailable')
  })
})

describe('metric labels', () => {
  it('knows the canonical metrics and keeps statement order', () => {
    expect(metricInfo('revenue')).toEqual({ label: 'Revenue', group: 'Income statement' })
    expect(metricInfo('total_assets').group).toBe('Balance sheet')
    expect(metricRank('revenue')).toBeLessThan(metricRank('net_income'))
    expect(metricRank('net_income')).toBeLessThan(metricRank('total_assets'))
  })

  it('still shows a metric it has never heard of', () => {
    expect(metricInfo('goodwill_impairment')).toEqual({
      label: 'Goodwill impairment',
      group: 'Other',
    })
    expect(metricRank('goodwill_impairment')).toBeGreaterThan(metricRank('basic_eps'))
  })
})

describe('safeExternalUrl', () => {
  it('lets only an https URL become a link', () => {
    expect(safeExternalUrl('https://www.sec.gov/Archives/x.htm')).toBe(
      'https://www.sec.gov/Archives/x.htm',
    )
    for (const hostile of [
      'javascript:alert(1)',
      'data:text/html,<script>1</script>',
      'http://www.sec.gov/x',
      '/relative/path',
      'not a url',
      '',
      null,
      undefined,
    ]) {
      expect(safeExternalUrl(hostile)).toBeNull()
    }
  })
})
