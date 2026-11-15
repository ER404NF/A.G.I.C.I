import { describe, expect, it } from 'vitest'
import {
  apiInstrumentSearchAdapter,
  describeResult,
  MAX_QUERY_CHARS,
  SEARCH_RESULT_LIMIT,
  statusWarning,
  type InstrumentSearchResult,
} from './instrument-search.adapter'
import { mockApi } from '../test/mock-api'

const base: InstrumentSearchResult = {
  instrumentId: 'i1',
  symbol: 'AAPL',
  displayName: 'Apple Inc.',
  instrumentType: 'EQUITY_COMMON',
  marketMic: 'XNAS',
  countryCode: 'US',
  status: 'ACTIVE',
  testInstrument: false,
  matchKind: 'SYMBOL_EXACT',
}

describe('describeResult / statusWarning', () => {
  it('states name, type and market', () => {
    expect(describeResult(base)).toBe('Apple Inc. · equity common · XNAS')
    expect(describeResult({ ...base, marketMic: null })).toBe('Apple Inc. · equity common')
  })

  it('never hides a non-active or test status', () => {
    expect(statusWarning(base)).toBeNull()
    expect(statusWarning({ ...base, status: 'DELISTED' })).toBe('Delisted')
    expect(statusWarning({ ...base, status: 'INACTIVE' })).toBe('Inactive')
    expect(statusWarning({ ...base, testInstrument: true })).toBe('Test issue')
  })
})

describe('apiInstrumentSearchAdapter', () => {
  it('calls the local search endpoint with a bounded query and maps identity fields only', async () => {
    const calls = mockApi({
      'GET /api/v1/instruments/search': {
        status: 200,
        body: {
          items: [
            {
              instrument_id: 'i1',
              symbol: 'AAPL',
              name: 'Apple Inc.',
              instrument_type: 'EQUITY_COMMON',
              primary_market: { mic: 'XNAS', country_code: 'US' },
              status: 'ACTIVE',
              provider_count: 3,
              test_instrument: false,
              match: { kind: 'SYMBOL_EXACT' },
            },
          ],
          master_as_of: null,
          next_cursor: null,
        },
      },
    })
    const results = await apiInstrumentSearchAdapter.search('x'.repeat(500))
    const url = new URL(calls[0]!.request.url)
    expect(url.searchParams.get('q')).toHaveLength(MAX_QUERY_CHARS)
    expect(url.searchParams.get('limit')).toBe(String(SEARCH_RESULT_LIMIT))
    expect(results).toEqual([base])
    expect(Object.keys(results[0]!)).not.toContain('provider_count')
  })

  it('throws on an API error so the combobox can show its failure state', async () => {
    mockApi({
      'GET /api/v1/instruments/search': {
        status: 422,
        body: { error: { code: 'VALIDATION_ERROR' } },
      },
    })
    await expect(apiInstrumentSearchAdapter.search('a')).rejects.toThrow()
  })
})
