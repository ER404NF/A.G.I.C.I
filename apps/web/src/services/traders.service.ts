import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import type { components } from '../api/schema'

export type Trader = components['schemas']['TraderOut']
export type TraderList = components['schemas']['TraderList']
export type TraderReview = components['schemas']['ReviewOut']
export type TraderRetirement = components['schemas']['RetirementOut']

function unwrap<T>(result: { data?: T; error?: unknown }): T {
  if (!result.data) throw new ApiRequestError(normalizeApiError(result.error))
  return result.data
}

const KEY = ['traders'] as const

export function useTraders() {
  return useQuery({
    queryKey: [...KEY, 'live'],
    queryFn: async () => unwrap(await api.GET('/api/v1/ai-traders')),
  })
}

export function useRetiredTraders() {
  return useQuery({
    queryKey: [...KEY, 'retired'],
    queryFn: async () => unwrap(await api.GET('/api/v1/ai-traders/retired')),
  })
}

function useRefresh() {
  const client = useQueryClient()
  return async () => {
    await client.invalidateQueries({ queryKey: KEY })
    await client.invalidateQueries({ queryKey: ['agent'] })
    await client.invalidateQueries({ queryKey: ['demo'] })
  }
}

export function useCreateTrader() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (body: {
      name: string
      wallet_id: string
      model_tag: string
      playbook: string
    }) => unwrap(await api.POST('/api/v1/ai-traders', { body })),
    onSuccess: refresh,
  })
}

export function useUpdateTrader() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (v: {
      traderId: string
      name?: string
      model_tag?: string
      playbook?: string
    }) => {
      const { traderId, ...body } = v
      return unwrap(
        await api.PATCH('/api/v1/ai-traders/{trader_id}', {
          params: { path: { trader_id: traderId } },
          body,
        }),
      )
    },
    onSuccess: refresh,
  })
}

export function usePauseTrader() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (v: { traderId: string; paused: boolean }) =>
      unwrap(
        await api.PUT('/api/v1/ai-traders/{trader_id}/paused', {
          params: { path: { trader_id: v.traderId } },
          body: { paused: v.paused },
        }),
      ),
    onSuccess: refresh,
  })
}

export function useReorderTraders() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (traderIds: string[]) =>
      unwrap(await api.POST('/api/v1/ai-traders/reorder', { body: { trader_ids: traderIds } })),
    onSuccess: refresh,
  })
}

export function useRetirementReview(traderId: string | null) {
  return useQuery({
    queryKey: [...KEY, 'review', traderId],
    enabled: traderId !== null,
    gcTime: 0,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/ai-traders/{trader_id}/retirement-review', {
          params: { path: { trader_id: traderId as string } },
        }),
      ),
  })
}

export function useRetireTrader() {
  const refresh = useRefresh()
  return useMutation({
    mutationFn: async (v: { traderId: string; lessons: string; playbook: string }) =>
      unwrap(
        await api.POST('/api/v1/ai-traders/{trader_id}/retire', {
          params: { path: { trader_id: v.traderId } },
          body: { lessons: v.lessons, playbook: v.playbook },
        }),
      ),
    onSuccess: refresh,
  })
}

export function useRetirement(traderId: string | null) {
  return useQuery({
    queryKey: [...KEY, 'retirement', traderId],
    enabled: traderId !== null,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/ai-traders/{trader_id}/retirement', {
          params: { path: { trader_id: traderId as string } },
        }),
      ),
  })
}
