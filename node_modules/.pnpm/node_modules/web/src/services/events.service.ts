import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'
import type { EventTypeName } from '../features/events/labels'

// M9.36: the events tied to one instrument. An event is the real-world thing (a filing, a rate
// decision); the news items about it are separate. Times are shown as the server sent them (UTC),
// and when the system first knew of an event is a different field from when it happened (M9.14).
export type MarketEvent = components['schemas']['trading_platform__api__routes__events__EventOut']
export type EventEntity = components['schemas']['EntityOut']
export type EventOutcomes = components['schemas']['EventOutcomesResponse']
export type OutcomeReading = components['schemas']['ReadingOut']

const PAGE = 20
const CHART_EVENT_LIMIT = 100 // the most one request returns

// Read by cursor, never by offset, so an event that arrives while the page is open neither repeats
// nor shifts one. Refreshes quietly while the page is open.
export function useInstrumentEvents(instrumentId: string) {
  return useInfiniteQuery({
    queryKey: queryKeys.instrumentEvents(instrumentId),
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam }) => {
      const { data, error } = await api.GET('/api/v1/instruments/{instrument_id}/events', {
        params: {
          path: { instrument_id: instrumentId },
          query: { limit: PAGE, ...(pageParam ? { cursor: pageParam } : {}) },
        },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    getNextPageParam: (last) => last.next_cursor,
    refetchInterval: 60_000,
    staleTime: 30_000,
  })
}

// The events of every company and of the macro world, newest first, optionally of one type.
export function useEventsFeed(eventType: EventTypeName | null) {
  return useInfiniteQuery({
    queryKey: queryKeys.eventsFeed(eventType ?? ''),
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam }) => {
      const { data, error } = await api.GET('/api/v1/events', {
        params: {
          query: {
            limit: PAGE,
            ...(eventType ? { event_type: eventType } : {}),
            ...(pageParam ? { cursor: pageParam } : {}),
          },
        },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    getNextPageParam: (last) => last.next_cursor,
    refetchInterval: 60_000,
    staleTime: 30_000,
  })
}

// The newest events of one instrument, as many as one request carries, for the markers on its chart.
// Older ones are not marked (and the chart would not show them unless it held that history).
export function useChartEvents(instrumentId: string) {
  return useQuery({
    queryKey: queryKeys.chartEvents(instrumentId),
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/instruments/{instrument_id}/events', {
        params: { path: { instrument_id: instrumentId }, query: { limit: CHART_EVENT_LIMIT } },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data.events
    },
    refetchInterval: 60_000,
    staleTime: 30_000,
  })
}

// M9.24: how the instrument's price moved after the event, from stored bars of one timeframe.
// Derived and kept apart from the evidence; fetched only when asked for (`enabled`).
export function useEventOutcomes(
  eventId: string,
  instrumentId: string,
  timeframeSeconds: number,
  enabled: boolean,
) {
  return useQuery({
    queryKey: queryKeys.eventOutcomes(eventId, instrumentId, timeframeSeconds),
    enabled,
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/events/{event_id}/price-outcomes', {
        params: {
          path: { event_id: eventId },
          query: { instrument_id: instrumentId, timeframe_seconds: timeframeSeconds },
        },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    staleTime: 5 * 60_000,
  })
}
