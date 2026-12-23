import { api, ApiRequestError, normalizeApiError } from '../api/client'

// M3.11.6: the search boundary. The production adapter calls the backend's
// local search projection (`GET /api/v1/instruments/search`) — never a market
// data provider — and maps the response to identity fields only. There is no
// price, change, volume or indicator on this type, so none can be displayed.
export interface InstrumentSearchResult {
  instrumentId: string
  symbol: string
  displayName: string
  instrumentType: string
  marketMic: string | null
  countryCode: string | null
  status: string
  testInstrument: boolean
  matchKind: string
}

export interface InstrumentSearchAdapter {
  search(query: string, signal?: AbortSignal): Promise<InstrumentSearchResult[]>
}

export const SEARCH_RESULT_LIMIT = 8
export const MAX_QUERY_CHARS = 200

export const apiInstrumentSearchAdapter: InstrumentSearchAdapter = {
  async search(query, signal) {
    const { data, error } = await api.GET('/api/v1/instruments/search', {
      params: {
        query: {
          q: query.slice(0, MAX_QUERY_CHARS),
          limit: SEARCH_RESULT_LIMIT,
        },
      },
      ...(signal ? { signal } : {}),
    })
    if (error || !data) throw new ApiRequestError(normalizeApiError(error))
    return data.items.map((item) => ({
      instrumentId: item.instrument_id,
      symbol: item.symbol,
      displayName: item.name,
      instrumentType: item.instrument_type,
      marketMic: item.primary_market.mic,
      countryCode: item.primary_market.country_code,
      status: item.status,
      testInstrument: item.test_instrument,
      matchKind: item.match.kind,
    }))
  },
}

// Human-readable subtitle: "Apple Inc. · EQUITY COMMON · XNAS". An unknown or
// inactive status is stated, never hidden (M3.12.7).
export function describeResult(result: InstrumentSearchResult): string {
  const type =
    result.instrumentType === 'FX_SPOT_PAIR'
      ? 'currency pair'
      : result.instrumentType.replaceAll('_', ' ').toLowerCase()
  const parts = [result.displayName, type]
  if (result.marketMic) parts.push(result.marketMic)
  return parts.join(' · ')
}

export function statusWarning(result: InstrumentSearchResult): string | null {
  if (result.testInstrument) return 'Test issue'
  if (result.status === 'ACTIVE') return null
  return result.status.charAt(0) + result.status.slice(1).toLowerCase()
}
