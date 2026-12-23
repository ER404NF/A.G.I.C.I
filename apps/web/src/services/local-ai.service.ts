import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import type { components } from '../api/schema'

export type LocalAi = components['schemas']['LocalAiOut']
export type LocalAiModel = components['schemas']['ModelAdviceOut']
export type LocalAiPull = components['schemas']['PullOut']

const KEY = ['meta', 'local-ai'] as const
const PROGRESS_MS = 1500

export function useLocalAi() {
  return useQuery({
    queryKey: KEY,
    staleTime: 30_000,
    // While a model is downloading, ask again often so the bar moves; otherwise stay quiet.
    refetchInterval: (query) =>
      query.state.data?.pulls.some((pull) => !pull.done) ? PROGRESS_MS : false,
    queryFn: async () => {
      const { data, error }: { data?: LocalAi; error?: unknown } = await api.GET('/api/v1/local-ai')
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
  })
}

export function useDownloadModel() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (tag: string) => {
      const { data, error }: { data?: LocalAiPull; error?: unknown } = await api.POST(
        '/api/v1/local-ai/pulls',
        { body: { tag } },
      )
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}
