import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'

export type WatchlistSummary = components['schemas']['WatchlistSummary']
export type WatchlistDetail = components['schemas']['WatchlistDetail']

type ListBody = components['schemas']['WatchlistList']

export function useWatchlistSummaries() {
  return useQuery({
    queryKey: queryKeys.watchlists,
    queryFn: async (): Promise<WatchlistSummary[]> => {
      // The generated type has no error body for this call: read it as unknown first.
      const { data, error }: { data?: ListBody; error?: unknown } =
        await api.GET('/api/v1/watchlists')
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data.watchlists
    },
    staleTime: 15_000,
  })
}

export interface Membership {
  watchlistId: string
  name: string
  itemCount: number
  present: boolean
}

export type MembershipState =
  { kind: 'loading' } | { kind: 'error' } | { kind: 'ready'; lists: Membership[] }

// Which of the user's lists already hold `instrumentId`. Reads each list's detail
// (cached under its own key, so the sidebar and this dialog share the requests).
export function useMembership(instrumentId: string): MembershipState {
  const summaries = useWatchlistSummaries()
  const details = useQueries({
    queries: (summaries.data ?? []).map((summary) => ({
      queryKey: queryKeys.watchlist(summary.watchlist_id),
      queryFn: async (): Promise<WatchlistDetail> => {
        const { data, error } = await api.GET('/api/v1/watchlists/{watchlist_id}', {
          params: { path: { watchlist_id: summary.watchlist_id } },
        })
        if (!data) throw new ApiRequestError(normalizeApiError(error))
        return data
      },
      staleTime: 15_000,
    })),
  })

  if (summaries.isError || details.some((d) => d.isError)) return { kind: 'error' }
  if (summaries.isPending || details.some((d) => d.isPending)) return { kind: 'loading' }
  return {
    kind: 'ready',
    lists: (summaries.data ?? []).map((summary, index) => ({
      watchlistId: summary.watchlist_id,
      name: summary.name,
      itemCount: summary.item_count,
      present: details[index]?.data?.items.some((i) => i.instrument_id === instrumentId) ?? false,
    })),
  }
}

// Human-readable message for a failed watchlist mutation.
export function mutationMessage(error: unknown): string {
  if (error instanceof ApiRequestError) {
    if (error.shape.code === 'CONFLICT') return 'You already have a watchlist with that name.'
    if (error.shape.code === 'WATCHLIST_VERSION_CONFLICT')
      return 'This watchlist changed elsewhere. Reload and try again.'
    if (error.shape.code === 'VALIDATION_ERROR') return error.shape.message
    if (error.shape.code === 'RESOURCE_NOT_FOUND')
      return 'That watchlist or instrument no longer exists.'
  }
  return 'Could not save the change. Nothing was changed.'
}

// What a mutation changed, so that only that is refetched. The per-list detail queries
// (`['watchlists', id]`) sit under the summaries key (`['watchlists']`), so invalidating the bare
// prefix refetches the detail of EVERY list the owner has: one request each, queued six at a time by
// the browser, ahead of the request that shows the change. That made every create/add/remove take
// time proportional to how many lists exist (and the awaited refresh below made the mutation wait for
// all of it), which is what timed out the e2e "save to a new watchlist" flow once an owner had a few
// dozen lists and several tabs were open. The screens read a list's detail for its `items` only (names
// and versions come from the summaries, which are always refetched), so a change to one list refreshes
// that list's detail and nothing else.
interface Changed {
  /** the lists whose items changed: their detail queries are refetched */
  lists?: readonly string[]
  /** archive/restore: the archived list changes too */
  archived?: boolean
}

function useRefreshAfterChange() {
  const queryClient = useQueryClient()
  return ({ lists = [], archived = false }: Changed = {}) =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: queryKeys.watchlists, exact: true }),
      ...lists.map((id) =>
        queryClient.invalidateQueries({ queryKey: queryKeys.watchlist(id), exact: true }),
      ),
      ...(archived
        ? [queryClient.invalidateQueries({ queryKey: queryKeys.archivedWatchlists, exact: true })]
        : []),
      queryClient.invalidateQueries({ queryKey: queryKeys.homeSavedSummary }),
    ])
}

export function useAddToWatchlist() {
  const refresh = useRefreshAfterChange()
  return useMutation({
    mutationFn: async (input: { watchlistId: string; instrumentId: string }) => {
      const { data, error } = await api.POST('/api/v1/watchlists/{watchlist_id}/items', {
        params: { path: { watchlist_id: input.watchlistId } },
        body: { instrument_id: input.instrumentId },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    onSuccess: (_data, input) => refresh({ lists: [input.watchlistId] }),
  })
}

export function useRemoveFromWatchlist() {
  const refresh = useRefreshAfterChange()
  return useMutation({
    mutationFn: async (input: { watchlistId: string; instrumentId: string }) => {
      const { response, error } = await api.DELETE(
        '/api/v1/watchlists/{watchlist_id}/items/{instrument_id}',
        {
          params: { path: { watchlist_id: input.watchlistId, instrument_id: input.instrumentId } },
        },
      )
      if (!response.ok) throw new ApiRequestError(normalizeApiError(error))
    },
    onSuccess: (_data, input) => refresh({ lists: [input.watchlistId] }),
  })
}

export function useCreateWatchlist() {
  const refresh = useRefreshAfterChange()
  return useMutation({
    mutationFn: async (name: string): Promise<WatchlistSummary> => {
      const { data, error } = await api.POST('/api/v1/watchlists', { body: { name } })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    // A new list changes no existing list: only the summaries gain an entry.
    onSuccess: () => refresh(),
  })
}

// -- management (rename / order / archive / export / import) -----------------------------

export interface ListWithItems {
  summary: WatchlistSummary
  detail: WatchlistDetail | undefined
}

export type ListsState =
  { kind: 'loading' } | { kind: 'error' } | { kind: 'ready'; lists: ListWithItems[] }

export function useListsWithItems(): ListsState {
  const summaries = useWatchlistSummaries()
  const details = useQueries({
    queries: (summaries.data ?? []).map((summary) => ({
      queryKey: queryKeys.watchlist(summary.watchlist_id),
      queryFn: async (): Promise<WatchlistDetail> => {
        const { data, error } = await api.GET('/api/v1/watchlists/{watchlist_id}', {
          params: { path: { watchlist_id: summary.watchlist_id } },
        })
        if (!data) throw new ApiRequestError(normalizeApiError(error))
        return data
      },
      staleTime: 15_000,
    })),
  })
  if (summaries.isError || details.some((d) => d.isError)) return { kind: 'error' }
  if (summaries.isPending || details.some((d) => d.isPending)) return { kind: 'loading' }
  return {
    kind: 'ready',
    lists: (summaries.data ?? []).map((summary, index) => ({
      summary,
      detail: details[index]?.data,
    })),
  }
}

export function useRenameWatchlist() {
  const refresh = useRefreshAfterChange()
  return useMutation({
    mutationFn: async (input: { watchlistId: string; name: string; expectedVersion: number }) => {
      const { data, error } = await api.PATCH('/api/v1/watchlists/{watchlist_id}', {
        params: { path: { watchlist_id: input.watchlistId } },
        body: { name: input.name, expected_version: input.expectedVersion },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    onSuccess: (_data, input) => refresh({ lists: [input.watchlistId] }),
  })
}

export function useArchiveWatchlist() {
  const refresh = useRefreshAfterChange()
  return useMutation({
    mutationFn: async (watchlistId: string) => {
      const { response, error } = await api.DELETE('/api/v1/watchlists/{watchlist_id}', {
        params: { path: { watchlist_id: watchlistId } },
      })
      if (!response.ok) throw new ApiRequestError(normalizeApiError(error))
    },
    onSuccess: (_data, watchlistId) => refresh({ lists: [watchlistId], archived: true }),
  })
}

export function useReorderWatchlists() {
  const refresh = useRefreshAfterChange()
  return useMutation({
    mutationFn: async (watchlistIds: string[]) => {
      const { data, error } = await api.POST('/api/v1/watchlists/reorder', {
        body: { watchlist_ids: watchlistIds },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    // Moves lists around, so every list's position and version changes, but the screens read those
    // from the summaries; no list's items changed.
    onSuccess: () => refresh(),
  })
}

export function useReorderItems() {
  const refresh = useRefreshAfterChange()
  return useMutation({
    mutationFn: async (input: {
      watchlistId: string
      instrumentIds: string[]
      expectedVersion: number
    }) => {
      const { data, error } = await api.POST('/api/v1/watchlists/{watchlist_id}/items/reorder', {
        params: { path: { watchlist_id: input.watchlistId } },
        body: { instrument_ids: input.instrumentIds, expected_version: input.expectedVersion },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    onSuccess: (_data, input) => refresh({ lists: [input.watchlistId] }),
  })
}

export async function fetchExport(format: 'json' | 'csv'): Promise<Blob> {
  const { data, error } = await api.GET('/api/v1/watchlists/export', {
    params: { query: { format } },
    parseAs: 'blob',
  })
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data as Blob
}

export interface ImportListReport {
  name: string
  would_create: boolean
  would_add: { row: number; symbol: string | null }[]
  already_present: { row: number; symbol: string | null }[]
  ambiguous: { row: number; symbol: string | null; reason: string | null }[]
  unresolved: { row: number; symbol: string | null; reason: string | null }[]
  error: string | null
}

export interface ImportReport {
  dry_run: boolean
  totals: {
    would_create: number
    would_add: number
    already_present: number
    ambiguous: number
    unresolved: number
  }
  watchlists: ImportListReport[]
}

export async function runImport(
  content: string,
  kind: 'json' | 'csv',
  dryRun: boolean,
): Promise<ImportReport> {
  const { data, error } = await api.POST('/api/v1/watchlists/import', {
    params: { query: { dry_run: dryRun } },
    // raw body: JSON export text, or CSV with an explicit content type
    body: content as never,
    bodySerializer: (body: unknown) => body as string,
    headers: { 'Content-Type': kind === 'csv' ? 'text/csv' : 'application/json' },
  })
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data as unknown as ImportReport
}

export function moved<T>(items: T[], index: number, delta: -1 | 1): T[] | null {
  const target = index + delta
  if (target < 0 || target >= items.length) return null
  const copy = items.slice()
  const [item] = copy.splice(index, 1)
  copy.splice(target, 0, item as T)
  return copy
}

export function useArchivedWatchlists() {
  return useQuery({
    queryKey: queryKeys.archivedWatchlists,
    queryFn: async (): Promise<WatchlistSummary[]> => {
      const { data, error }: { data?: ListBody; error?: unknown } = await api.GET(
        '/api/v1/watchlists/archived',
      )
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data.watchlists
    },
    staleTime: 15_000,
  })
}

export function useRestoreWatchlist() {
  const refresh = useRefreshAfterChange()
  return useMutation({
    mutationFn: async (watchlistId: string): Promise<WatchlistSummary> => {
      const { data, error } = await api.POST('/api/v1/watchlists/{watchlist_id}/restore', {
        params: { path: { watchlist_id: watchlistId } },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    onSuccess: (_data, watchlistId) => refresh({ lists: [watchlistId], archived: true }),
  })
}
