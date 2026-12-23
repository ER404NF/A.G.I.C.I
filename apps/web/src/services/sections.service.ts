import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import type { components } from '../api/schema'

export type SectionLayout = components['schemas']['SectionLayoutOut']
export type MarketNote = components['schemas']['NoteOut']

function unwrap<T>(result: { data?: T; error?: unknown }): T {
  if (!result.data) throw new ApiRequestError(normalizeApiError(result.error))
  return result.data
}

export function useSections(watchlistId: string) {
  return useQuery({
    queryKey: ['sections', watchlistId],
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/watchlists/{watchlist_id}/sections', {
          params: { path: { watchlist_id: watchlistId } },
        }),
      ),
  })
}

function useRefreshSections(watchlistId: string) {
  const client = useQueryClient()
  return () => client.invalidateQueries({ queryKey: ['sections', watchlistId] })
}

export function useCreateSection(watchlistId: string) {
  const refresh = useRefreshSections(watchlistId)
  return useMutation({
    mutationFn: async (name: string) =>
      unwrap(
        await api.POST('/api/v1/watchlists/{watchlist_id}/sections', {
          params: { path: { watchlist_id: watchlistId } },
          body: { name },
        }),
      ),
    onSuccess: refresh,
  })
}

export function useRenameSection(watchlistId: string) {
  const refresh = useRefreshSections(watchlistId)
  return useMutation({
    mutationFn: async (v: { sectionId: string; name: string }) =>
      unwrap(
        await api.PATCH('/api/v1/watchlists/{watchlist_id}/sections/{section_id}', {
          params: { path: { watchlist_id: watchlistId, section_id: v.sectionId } },
          body: { name: v.name },
        }),
      ),
    onSuccess: refresh,
  })
}

export function useDeleteSection(watchlistId: string) {
  const refresh = useRefreshSections(watchlistId)
  return useMutation({
    mutationFn: async (sectionId: string) =>
      unwrap(
        await api.DELETE('/api/v1/watchlists/{watchlist_id}/sections/{section_id}', {
          params: { path: { watchlist_id: watchlistId, section_id: sectionId } },
        }),
      ),
    onSuccess: refresh,
  })
}

export function useReorderSections(watchlistId: string) {
  const refresh = useRefreshSections(watchlistId)
  return useMutation({
    mutationFn: async (sectionIds: string[]) =>
      unwrap(
        await api.POST('/api/v1/watchlists/{watchlist_id}/sections/reorder', {
          params: { path: { watchlist_id: watchlistId } },
          body: { section_ids: sectionIds },
        }),
      ),
    onSuccess: refresh,
  })
}

export function useAssignSection(watchlistId: string) {
  const refresh = useRefreshSections(watchlistId)
  return useMutation({
    mutationFn: async (v: { instrumentId: string; sectionId: string | null }) =>
      unwrap(
        await api.PUT('/api/v1/watchlists/{watchlist_id}/sections/assign', {
          params: { path: { watchlist_id: watchlistId } },
          body: { instrument_id: v.instrumentId, section_id: v.sectionId },
        }),
      ),
    onSuccess: refresh,
  })
}

export function useMarketNotes(dismissed = false) {
  return useQuery({
    queryKey: ['market-notes', dismissed],
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/market-notes', { params: { query: { dismissed } } })).notes,
  })
}

export function useAddNote() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (text: string) =>
      unwrap(await api.POST('/api/v1/market-notes', { body: { text } })),
    onSuccess: () => client.invalidateQueries({ queryKey: ['market-notes'] }),
  })
}

export function useDismissNote() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (v: { noteId: string; dismissed: boolean }) =>
      unwrap(
        await api.PUT('/api/v1/market-notes/{note_id}/dismissed', {
          params: { path: { note_id: v.noteId } },
          body: { dismissed: v.dismissed },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: ['market-notes'] }),
  })
}
