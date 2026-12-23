import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import type { components } from '../api/schema'

export type NewsStorage = components['schemas']['StorageOut']

export function useNewsStorage() {
  return useQuery({
    queryKey: ['news', 'storage'],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/news/storage')
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
  })
}

export function useSetNewsStorage() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (shrinkAfterDays: number | null) => {
      const { data, error } = await api.PUT('/api/v1/news/storage', {
        body: { shrink_after_days: shrinkAfterDays },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    // the headlines are shown short or full by this setting, so they are read again
    onSuccess: () => client.invalidateQueries({ queryKey: ['news'] }),
  })
}
