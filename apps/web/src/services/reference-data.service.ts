import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import { queryKeys } from '../api/query-keys'

// M5.119-M5.122 (05-B9): dated reference values (ECB rates). They live under /reference-data, apart
// from prices: never OHLC, never live. Values stay exact decimal strings and each observation keeps
// its DATE; nothing here invents a time of day.

export interface ReferenceSeriesInfo {
  seriesId: string
  providerId: string
  seriesKey: string
  displayName: string
  quality: string
}

export interface ReferenceObservation {
  date: string // YYYY-MM-DD
  value: string
  revision: number
  quality: string
}

export interface ReferenceObservations {
  series: ReferenceSeriesInfo
  observations: ReferenceObservation[]
  note: string
}

export async function fetchReferenceSeries(signal?: AbortSignal): Promise<ReferenceSeriesInfo[]> {
  const { data, error } = await api.GET('/api/v1/reference-data/series', {
    ...(signal === undefined ? {} : { signal }),
  })
  if (error) throw error
  return data.series.map((series) => ({
    seriesId: series.series_id,
    providerId: series.provider_id,
    seriesKey: series.series_key,
    displayName: series.display_name,
    quality: series.quality,
  }))
}

export async function fetchReferenceObservations(
  seriesId: string,
  signal?: AbortSignal,
): Promise<ReferenceObservations> {
  const { data, error } = await api.GET('/api/v1/reference-data/series/{series_id}/observations', {
    params: { path: { series_id: seriesId } },
    ...(signal === undefined ? {} : { signal }),
  })
  if (error) throw error
  return {
    series: {
      seriesId: data.series.series_id,
      providerId: data.series.provider_id,
      seriesKey: data.series.series_key,
      displayName: data.series.display_name,
      quality: data.series.quality,
    },
    observations: data.observations.map((o) => ({
      date: o.observation_date,
      value: o.value,
      revision: o.revision,
      quality: o.quality,
    })),
    note: data.note,
  }
}

export function useReferenceSeries(enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.referenceSeries,
    queryFn: ({ signal }) => fetchReferenceSeries(signal),
    enabled,
    staleTime: 5 * 60_000,
    retry: false,
  })
}

export function useReferenceObservations(seriesId: string | null) {
  return useQuery({
    queryKey: queryKeys.referenceObservations(seriesId ?? ''),
    queryFn: ({ signal }) => fetchReferenceObservations(seriesId ?? '', signal),
    enabled: seriesId !== null,
    retry: false,
  })
}
