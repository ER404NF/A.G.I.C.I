import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import { queryKeys } from '../api/query-keys'

// Whether the server has a model for the assistant to talk to (M10.1). A failed or unfinished
// request is "not known", which the panel treats as "not connected": it never claims a connection
// it has not seen.
export interface AiStatus {
  configured: boolean
  model: string | null
}

export async function fetchAiStatus(): Promise<AiStatus> {
  const { data, error } = await api.GET('/api/v1/ai/status')
  if (!data) throw new Error(`status unavailable: ${JSON.stringify(error)}`)
  return data
}

/** Whether the panel has a model to talk to (it decides how roomy the modal is). */
export function useAiConfigured(): boolean {
  return useAiStatus(true).data?.configured === true
}

export function useAiStatus(enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.aiStatus,
    queryFn: fetchAiStatus,
    enabled,
    staleTime: 60_000,
    retry: false,
  })
}
