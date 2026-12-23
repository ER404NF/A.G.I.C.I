import { useQuery } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import type { components } from '../api/schema'

export type AgentStatus = components['schemas']['AgentStatusOut']

export function useAgentStatus() {
  return useQuery({
    queryKey: ['agent', 'status'],
    refetchInterval: 5000,
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/agent/status')
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
  })
}
