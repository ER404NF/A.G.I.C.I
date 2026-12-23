import { useQuery } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'

// M8.65-M8.68: read-only filings and fundamentals. Every number here comes from the server with
// its provenance; the client never computes, converts or fills in a value (M2.55).
export type MetricPoint = components['schemas']['MetricPointOut']
export type DerivedPoint = components['schemas']['DerivedPointOut']
export type FilingSummary = components['schemas']['FilingOut']
export type CompanyEvent =
  components['schemas']['trading_platform__api__routes__fundamentals__EventOut']

export type FilingDiff = components['schemas']['DiffResponse']
export type DiffLine = components['schemas']['DiffLineOut']

export type FundamentalsPeriod = 'quarterly' | 'annual' | 'ttm'
export type DiffMode =
  | 'period_over_period'
  | 'year_over_year'
  | 'filing_vs_previous_version'
  | 'amendment_diff'
export type AmendmentFilter = 'include' | 'exclude' | 'only'

// `ttm` values are computed on the server from quarters and arrive in a different shape
// (formula, inputs, and UNAVAILABLE with a reason), so the two are kept apart by `mode`.
export type FundamentalsView =
  | { mode: 'values'; metrics: Record<string, MetricPoint[]> }
  | { mode: 'ttm'; metrics: Record<string, DerivedPoint[]> }

// Enough periods that balance-sheet dates still line up with the duration columns of an annual
// view; the table shows only the newest few columns.
const PERIODS_REQUESTED = 20

export function useIssuerFundamentals(issuerId: string, period: FundamentalsPeriod, asOf?: string) {
  return useQuery({
    queryKey: queryKeys.fundamentals(issuerId, period, asOf),
    queryFn: async (): Promise<FundamentalsView> => {
      const { data, error } = await api.GET('/api/v1/issuers/{issuer_id}/fundamentals', {
        params: {
          path: { issuer_id: issuerId },
          query: { period, periods: PERIODS_REQUESTED, ...(asOf ? { as_of: asOf } : {}) },
        },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      if (data.period === 'ttm') {
        return { mode: 'ttm', metrics: data.metrics as Record<string, DerivedPoint[]> }
      }
      return { mode: 'values', metrics: data.metrics as Record<string, MetricPoint[]> }
    },
    staleTime: 60_000,
  })
}

export function useFilingDetail(filingId: string | null) {
  return useQuery({
    queryKey: queryKeys.filing(filingId ?? ''),
    enabled: filingId !== null,
    queryFn: async (): Promise<FilingSummary> => {
      const { data, error } = await api.GET('/api/v1/filings/{filing_id}', {
        params: { path: { filing_id: filingId ?? '' } },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    staleTime: 5 * 60_000,
  })
}

export interface FilingsFilter {
  form: string | null
  amendments: AmendmentFilter
  limit: number
}

export function useIssuerFilings(issuerId: string, filter: FilingsFilter) {
  return useQuery({
    queryKey: queryKeys.filings(issuerId, filter.form ?? '', filter.amendments, filter.limit),
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/issuers/{issuer_id}/filings', {
        params: {
          path: { issuer_id: issuerId },
          query: {
            ...(filter.form ? { form: filter.form } : {}),
            amendments: filter.amendments,
            limit: filter.limit,
          },
        },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    staleTime: 60_000,
  })
}

export function useIssuerEvents(issuerId: string, limit: number) {
  return useQuery({
    queryKey: queryKeys.events(issuerId, limit),
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/issuers/{issuer_id}/events', {
        params: { path: { issuer_id: issuerId }, query: { limit } },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    staleTime: 60_000,
  })
}

// M8.33-M8.34: one filing's numbers set against another's. Fetched only once both are chosen.
export function useFilingDiff(current: string | null, previous: string | null, mode: DiffMode) {
  return useQuery({
    queryKey: queryKeys.filingDiff(current ?? '', previous ?? '', mode),
    enabled: current !== null && previous !== null && current !== previous,
    queryFn: async (): Promise<FilingDiff> => {
      const { data, error } = await api.GET('/api/v1/filings/{filing_id}/diff', {
        params: {
          path: { filing_id: current ?? '' },
          query: { against: previous ?? '', mode },
        },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    staleTime: 5 * 60_000,
  })
}
