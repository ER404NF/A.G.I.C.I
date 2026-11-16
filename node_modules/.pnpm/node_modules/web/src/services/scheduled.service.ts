import { useInfiniteQuery } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'

// M9.22, M9.36: the calendar of things that are going to happen. Each entry is the calendar as this
// app recorded it: its time and firmness are revisions, kept, and the latest one is `current`.
export type ScheduledEvent = components['schemas']['ScheduledEventOut']
export type ScheduledRevision = components['schemas']['ScheduledRevisionOut']
export type ScheduleScope = 'upcoming' | 'recent'

const PAGE = 50
const DAY_MS = 86_400_000

// "Upcoming" starts now; "recent" also reaches back thirty days, to see what has just happened and
// whether it moved first. The start is taken when the request is made, not when the page was drawn.
export function useScheduledEvents(scope: ScheduleScope, includeCancelled: boolean) {
  return useInfiniteQuery({
    queryKey: queryKeys.scheduledEvents(scope, includeCancelled),
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam }) => {
      const from = new Date(Date.now() - (scope === 'recent' ? 30 * DAY_MS : 0)).toISOString()
      const { data, error } = await api.GET('/api/v1/scheduled-events', {
        params: {
          query: {
            from,
            limit: PAGE,
            ...(includeCancelled ? { include_cancelled: true } : {}),
            ...(pageParam ? { cursor: pageParam } : {}),
          },
        },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    getNextPageParam: (last) => last.next_cursor,
    refetchInterval: 5 * 60_000,
    staleTime: 60_000,
  })
}
