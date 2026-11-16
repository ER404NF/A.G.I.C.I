import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import { queryKeys } from '../api/query-keys'

// `GET /api/v1/system/info` — real, non-sensitive build info (M1.5.4).
export function useSystemInfo() {
  return useQuery({
    queryKey: queryKeys.systemInfo,
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/system/info')
      if (error) throw error
      return data
    },
  })
}
