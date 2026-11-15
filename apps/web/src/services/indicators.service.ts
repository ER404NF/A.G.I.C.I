import { useQuery } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import type { components } from '../api/schema'

// M6: the browser sends an instrument, a timeframe, a time range and a list of indicator requests;
// the SERVER chooses the data source and calculates. Nothing here computes an indicator.
export type IndicatorRegistry = components['schemas']['RegistryResponse']
export type IndicatorCalculation = components['schemas']['CalculateResponse']
export type IndicatorRequest = components['schemas']['IndicatorRequestIn']

export function useIndicatorRegistry() {
  return useQuery({
    queryKey: ['indicators', 'registry'],
    staleTime: 60 * 60_000, // the registry only changes with a deploy
    queryFn: async (): Promise<IndicatorRegistry> => {
      const { data, error } = await api.GET('/api/v1/indicators/registry')
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
  })
}

export interface CalculationParams {
  instrumentId: string
  timeframe: string
  startNs: string
  endNs: string // exclusive
  indicators: IndicatorRequest[]
}

export async function calculateIndicators(
  params: CalculationParams,
  signal?: AbortSignal,
): Promise<IndicatorCalculation> {
  const { data, error } = await api.POST('/api/v1/indicators/calculate', {
    body: {
      instrument_id: params.instrumentId,
      timeframe: params.timeframe,
      start_ns: params.startNs,
      end_ns: params.endNs,
      session_policy: 'REGULAR_ONLY',
      adjustment_mode: 'RAW',
      indicators: params.indicators,
    },
    ...(signal === undefined ? {} : { signal }),
  })
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data
}

// `live`: the chart also receives this calculation's new values over the market-data socket, so it
// is kept as it is (no refetch on window focus or by age) and fetched again only when the server
// says so (M6.130-M6.133) or the chart's own request changes.
export function useIndicatorCalculation(params: CalculationParams | null, live = false) {
  return useQuery<IndicatorCalculation>({
    queryKey: ['indicators', 'calculate', params],
    enabled: params !== null && params.indicators.length > 0,
    ...(live ? { staleTime: Infinity, refetchOnWindowFocus: false } : {}),
    // a chart redraws from the previous answer while the next one loads instead of flashing empty
    placeholderData: (previous: IndicatorCalculation | undefined) => previous,
    queryFn: ({ signal }) => {
      if (params === null) throw new Error('unreachable: the query is disabled without params')
      return calculateIndicators(params, signal)
    },
  })
}
