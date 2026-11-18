import { useQuery } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'

// M9.23: what an official release said, what was expected and how far apart they were. A surprise or
// a standardized surprise is absent when it cannot honestly be said, and then `reason` says why:
// a missing number is never a zero.
export type MacroReleases = components['schemas']['MacroReleasesResponse']
export type MacroRelease = MacroReleases['releases'][number]
export type MacroValue = MacroRelease['actual']
export type MacroReason = NonNullable<MacroRelease['surprise']['reason']>

// Enough for a few years of a monthly series; the API's own ceiling is higher.
const RELEASES = 36

export function useMacroSeries() {
  return useQuery({
    queryKey: queryKeys.macroSeries,
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/macro-series')
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data.series
    },
    staleTime: 60_000,
  })
}

export function useMacroReleases(seriesKey: string | null) {
  return useQuery({
    queryKey: queryKeys.macroReleases(seriesKey ?? ''),
    enabled: seriesKey !== null,
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/macro-releases', {
        params: { query: { series_key: seriesKey ?? '', limit: RELEASES } },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    refetchInterval: 5 * 60_000,
    staleTime: 60_000,
  })
}
