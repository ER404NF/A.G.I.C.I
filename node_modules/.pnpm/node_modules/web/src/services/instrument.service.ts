import { useQuery } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'

// `GET /api/v1/instruments/{id}` — identity, aliases, identifiers, issuer, venue,
// lifecycle, provider availability and a provenance summary. There is no price,
// change, volume or indicator in this response (M3.11.6/7) and none is invented.
export type InstrumentDetail = components['schemas']['InstrumentDetailOut']

export const LIFECYCLE_WARNINGS: Record<string, string> = {
  LIFECYCLE_INACTIVE:
    'This instrument is inactive. It stays saved, but the source no longer lists it.',
  LIFECYCLE_DELISTED: 'This instrument is delisted. It stays saved for your research history.',
  LIFECYCLE_SUSPENDED: 'Trading in this instrument is suspended.',
  LIFECYCLE_UNKNOWN: 'The current status of this instrument could not be determined.',
  LIFECYCLE_MATURED: 'This instrument has matured.',
  TEST_INSTRUMENT: 'This is an exchange test issue, not a real security.',
  UNCLASSIFIED: 'This instrument has not been classified yet, so its type is unknown.',
}

export function useInstrumentDetail(instrumentId: string) {
  return useQuery({
    queryKey: queryKeys.instrument(instrumentId),
    queryFn: async (): Promise<InstrumentDetail> => {
      const { data, error } = await api.GET('/api/v1/instruments/{instrument_id}', {
        params: { path: { instrument_id: instrumentId } },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    staleTime: 60_000,
  })
}

// A malformed id (the router accepts any segment) is answered with a 422 that
// means the same to the reader as a 404: there is no such instrument.
export function isNotFound(error: unknown): boolean {
  if (!(error instanceof ApiRequestError)) return false
  return error.shape.code === 'RESOURCE_NOT_FOUND' || error.shape.code === 'VALIDATION_ERROR'
}
