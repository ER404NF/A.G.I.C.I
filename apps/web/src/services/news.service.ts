import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'

// M9.36: the news feed, one item with its revisions, and the sources with their health. Every
// timestamp is shown as the server sent it (UTC), and the publisher's time and the time this app
// first saw the item are two different fields that are never merged (M9.0).
export type NewsItem = components['schemas']['NewsItemOut']
export type NewsDetail = components['schemas']['NewsDetailResponse']
export type NewsSource = components['schemas']['trading_platform__api__routes__news__SourceOut']
export type FeedHealth = components['schemas']['FeedHealthOut']
export type SourceLatency = components['schemas']['SourceLatencyOut']
export type NewsLatency = components['schemas']['LatencyResponse']

export type Venue = components['schemas']['VenueOut']

// M9.26: every filter the page offers. The ones that go through an event (instrument, watchlist,
// event type, market, country) only match items that ARE events, which is why an item with no
// company is absent from them rather than shown unfiltered. Times are typed and read as UTC, as
// every time on the page is shown.
export interface NewsFilters {
  q: string
  sourceId: string | null
  officialOnly: boolean
  updatesOnly: boolean
  instrument: { id: string; label: string } | null
  watchlistId: string | null
  eventType: string | null
  market: string | null
  country: string | null
  language: string
  from: string
  to: string
}

export const EMPTY_FILTERS: NewsFilters = {
  q: '',
  sourceId: null,
  officialOnly: false,
  updatesOnly: false,
  instrument: null,
  watchlistId: null,
  eventType: null,
  market: null,
  country: null,
  language: '',
  from: '',
  to: '',
}

export function hasFilters(filters: NewsFilters): boolean {
  return (
    filters.q.trim() !== '' ||
    filters.sourceId !== null ||
    filters.officialOnly ||
    filters.updatesOnly ||
    hasMoreFilters(filters)
  )
}

// the filters behind "More filters": when any is set the panel stays open
export function hasMoreFilters(filters: NewsFilters): boolean {
  return (
    filters.instrument !== null ||
    filters.watchlistId !== null ||
    filters.eventType !== null ||
    filters.market !== null ||
    filters.country !== null ||
    filters.language.trim() !== '' ||
    filters.from !== '' ||
    filters.to !== ''
  )
}

// "2026-10-19T08:30" from a datetime-local input, read as UTC
export function utcInstant(value: string): string | undefined {
  return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value) ? `${value}:00Z` : undefined
}

// The request for a set of filters; a filter that is not set is not sent.
export function newsQuery(filters: NewsFilters) {
  const from = utcInstant(filters.from)
  const to = utcInstant(filters.to)
  return {
    ...(filters.q.trim() ? { q: filters.q.trim() } : {}),
    ...(filters.sourceId ? { source_id: filters.sourceId } : {}),
    ...(filters.officialOnly ? { official_only: true } : {}),
    ...(filters.updatesOnly ? { corrections_only: true } : {}),
    ...(filters.instrument ? { instrument_id: filters.instrument.id } : {}),
    ...(filters.watchlistId ? { watchlist_id: filters.watchlistId } : {}),
    ...(filters.eventType ? { event_type: filters.eventType } : {}),
    ...(filters.market ? { market: filters.market } : {}),
    ...(filters.country ? { country: filters.country } : {}),
    ...(filters.language.trim() ? { language: filters.language.trim() } : {}),
    ...(from ? { observed_from: from } : {}),
    ...(to ? { observed_to: to } : {}),
  }
}

export function useVenues() {
  return useQuery({
    queryKey: queryKeys.venues,
    queryFn: async (): Promise<Venue[]> => {
      const { data, error } = await api.GET('/api/v1/venues')
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data.venues
    },
    staleTime: 5 * 60_000,
  })
}

const PAGE = 30

// A feed is read by cursor, never by offset, so a feed that gains items while it is read neither
// repeats nor skips one. It refreshes quietly while the page is open; live push is a later step.
export function useNewsFeed(filters: NewsFilters) {
  return useInfiniteQuery({
    queryKey: queryKeys.news(newsQuery(filters)),
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam }) => {
      const { data, error } = await api.GET('/api/v1/news', {
        params: {
          query: {
            limit: PAGE,
            ...newsQuery(filters),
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

export function useNewsDetail(newsId: string | null) {
  return useQuery({
    queryKey: queryKeys.newsItem(newsId ?? ''),
    enabled: newsId !== null,
    queryFn: async (): Promise<NewsDetail> => {
      const { data, error } = await api.GET('/api/v1/news/{news_id}', {
        params: { path: { news_id: newsId ?? '' } },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    staleTime: 5 * 60_000,
  })
}

export function useNewsSources() {
  return useQuery({
    queryKey: queryKeys.newsSources,
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/news/sources')
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    staleTime: 30_000,
    refetchInterval: 60_000,
  })
}

// M9.39: how late each source's items reach this app, over the last week. Two of the four legs M9.39
// names can be measured from what is stored; the response lists the two that cannot.
export function useNewsLatency() {
  return useQuery({
    queryKey: queryKeys.newsLatency,
    queryFn: async () => {
      const { data, error } = await api.GET('/api/v1/news/latency', {
        params: { query: { hours: 24 * 7 } },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    staleTime: 60_000,
    refetchInterval: 5 * 60_000,
  })
}
