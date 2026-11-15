import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'

// `GET /api/v1/instrument-master/sources` — what the LOCAL database knows about each
// instrument-master source (M3.15). No credentials or raw error bodies are in it.
export type SourceHealth = components['schemas']['SourceHealthOut']
export type HealthState = 'HEALTHY' | 'STALE' | 'FAILED' | 'BLOCKED' | 'DISABLED' | 'NEVER_SYNCED'

export const HEALTH_LABELS: Record<HealthState, string> = {
  HEALTHY: 'Healthy',
  STALE: 'Stale',
  FAILED: 'Last refresh failed',
  BLOCKED: 'Blocked',
  DISABLED: 'Disabled',
  NEVER_SYNCED: 'Never refreshed',
}

export function healthLabel(state: string): string {
  return HEALTH_LABELS[state as HealthState] ?? state
}

export function useSourceHealth() {
  return useQuery({
    queryKey: queryKeys.instrumentMasterSources,
    queryFn: async (): Promise<SourceHealth[]> => {
      const { data, response } = await api.GET('/api/v1/instrument-master/sources')
      if (!response.ok || !data) throw new Error('source health unavailable')
      return data.sources
    },
    staleTime: 60_000,
    retry: false,
  })
}
