import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'
import type { Freshness } from '../features/chart/chart-engine/chart-status'

// M4.132: `useMarketBars` returns DOMAIN data, not chart data. Prices and volumes stay exact
// decimal strings and timestamps stay nanosecond strings; the M5 chart adapter converts them with
// `decimalToChartNumber` / `nsToMilliseconds` (src/lib/decimal.ts). Nothing here knows about a
// chart library.

type BarsResponse = components['schemas']['BarsResponse']
type BarOut = components['schemas']['BarOut']

export interface MarketBar {
  startNs: string
  endNs: string
  open: string
  high: string
  low: string
  close: string
  volume: string
  vwap: string | null // null = the source did not provide it (never 0)
  tradeCount: number | null
  sessionKind: string
  revision: number
  settlementState: string
  aggregationOrigin: string
}

export interface MarketSeriesSource {
  providerId: string
  feedId: string
  quality: string
}

export interface MarketBarsResult {
  instrumentId: string
  timeframeSeconds: number
  // null when the resolved source has no stored data: NOTHING is substituted (see the reason)
  source: MarketSeriesSource | null
  unavailableReason: string | null
  // what the provider's answer means for the reader, in plain words; can come with candles
  notice?: { code: string; message: string } | null
  qualityChanged: boolean
  fallbackReason: string | null
  bars: MarketBar[]
  truncated: boolean
  excludedUnknownSession: number
  coverage: {
    complete: boolean // true only when the range is inside covered time with no open gap
    covered: { startNs: string; endNs: string }[]
    gaps: { startNs: string; endNs: string; reason: string; status: string }[]
  }
}

export function toMarketBar(bar: BarOut): MarketBar {
  return {
    startNs: bar.bar_start_ns,
    endNs: bar.bar_end_ns,
    open: bar.open,
    high: bar.high,
    low: bar.low,
    close: bar.close,
    volume: bar.volume,
    vwap: bar.vwap,
    tradeCount: bar.trade_count,
    sessionKind: bar.session_kind,
    revision: bar.revision,
    settlementState: bar.settlement_state,
    aggregationOrigin: bar.aggregation_origin,
  }
}

// The generated type says `[string, string]`; openapi-fetch hands back plain arrays, so the
// wire shape is accepted loosely and checked here.
type WireBars = Omit<BarsResponse, 'coverage'> & {
  coverage: Omit<BarsResponse['coverage'], 'covered'> & { covered: readonly (readonly string[])[] }
}

function interval(pair: readonly string[]): { startNs: string; endNs: string } {
  const [startNs, endNs] = pair
  if (startNs === undefined || endNs === undefined) throw new Error('malformed coverage interval')
  return { startNs, endNs }
}

export function toMarketBarsResult(response: WireBars): MarketBarsResult {
  return {
    instrumentId: response.instrument_id,
    timeframeSeconds: response.timeframe_seconds,
    source: response.source
      ? {
          providerId: response.source.provider_id,
          feedId: response.source.feed_id,
          quality: response.source.quality,
        }
      : null,
    unavailableReason: response.unavailable_reason,
    ...(response.notice ? { notice: response.notice } : {}),
    qualityChanged: response.quality_changed,
    fallbackReason: response.fallback_reason,
    bars: response.bars.map(toMarketBar),
    truncated: response.truncated,
    excludedUnknownSession: response.excluded_unknown_session,
    coverage: {
      complete: response.coverage.complete,
      covered: response.coverage.covered.map(interval),
      gaps: response.coverage.gaps.map((gap) => ({
        startNs: gap.start_ns,
        endNs: gap.end_ns,
        reason: gap.reason,
        status: gap.status,
      })),
    },
  }
}

export interface MarketBarsParams {
  instrumentId: string
  timeframeSeconds: number
  start: string // ISO 8601, UTC
  end: string // exclusive
  sessionPolicy?: 'REGULAR_ONLY' | 'EXTENDED' | 'ALL_PROVIDER' | 'CONTINUOUS' | 'REFERENCE_DAILY'
}

// `GET /api/v1/market-data/bars`. The browser sends an instrument and a range only: the SERVER
// picks the provider, and the answer says which one it was.
export function useMarketBars(params: MarketBarsParams | null) {
  return useQuery({
    queryKey: queryKeys.marketBars(
      params?.instrumentId ?? '',
      params?.timeframeSeconds ?? 0,
      params?.start ?? '',
      params?.end ?? '',
      params?.sessionPolicy ?? 'REGULAR_ONLY',
    ),
    enabled: params !== null,
    queryFn: async () => {
      if (params === null) throw new Error('unreachable: the query is disabled without params')
      return fetchMarketBars(params)
    },
  })
}

// The same request without React, so the chart session can call it with an abort signal.
export async function fetchMarketBars(
  params: MarketBarsParams,
  signal?: AbortSignal,
): Promise<MarketBarsResult> {
  const { data, error } = await api.GET('/api/v1/market-data/bars', {
    params: {
      query: {
        instrument_id: params.instrumentId,
        timeframe: params.timeframeSeconds,
        start: params.start,
        end: params.end,
        session_policy: params.sessionPolicy ?? 'REGULAR_ONLY',
      },
    },
    ...(signal === undefined ? {} : { signal }),
  })
  if (error) throw error
  return toMarketBarsResult(data)
}

// -- freshness of the newest value (M5.52, 05-B5) -------------------------------------------------
// `GET /api/v1/market-data/latest`: the SERVER decides how fresh a value is (it knows the market
// state and the connection); the browser only shows the answer. A word it does not know is
// UNKNOWN ("no data"), never a green label.
const FRESHNESS_VALUES: readonly Freshness[] = [
  'LIVE',
  'NEAR_LIVE',
  'DELAYED',
  'REFERENCE_DAILY',
  'STALE',
  'OFFLINE',
  'UNKNOWN',
]

export function toFreshness(value: string): Freshness {
  return FRESHNESS_VALUES.find((known) => known === value) ?? 'UNKNOWN'
}

export interface ChartFreshness {
  freshness: Freshness
  ageSeconds: number | null
  reason: string
  source: MarketSeriesSource | null
}

export async function fetchChartFreshness(
  instrumentId: string,
  signal?: AbortSignal,
): Promise<ChartFreshness | null> {
  const { data, error } = await api.GET('/api/v1/market-data/latest', {
    params: { query: { instrument_ids: [instrumentId] } },
    ...(signal === undefined ? {} : { signal }),
  })
  if (error) throw error
  const item = data.items.find((entry) => entry.instrument_id === instrumentId)
  if (item === undefined) return null
  return {
    freshness: toFreshness(item.freshness),
    ageSeconds: item.age_seconds,
    reason: item.freshness_reason,
    source: item.source
      ? {
          providerId: item.source.provider_id,
          feedId: item.source.feed_id,
          quality: item.source.quality,
        }
      : null,
  }
}

// Re-asked on a slow timer: a value going stale with no event to say so is exactly what this shows.
export const FRESHNESS_REFRESH_MS = 30_000

export function useChartFreshness(instrumentId: string) {
  return useQuery({
    queryKey: queryKeys.marketLatest(instrumentId),
    queryFn: ({ signal }) => fetchChartFreshness(instrumentId, signal),
    refetchInterval: FRESHNESS_REFRESH_MS,
    retry: false,
  })
}

// -- what each source can provide (M5.35, 05-B5) ----------------------------------------------------
export interface SourceHistoryLimits {
  // provider id -> `intraday_history_days` (null = the source has no such limit)
  intradayDaysByProvider: ReadonlyMap<string, number | null>
}

export async function fetchSourceHistoryLimits(signal?: AbortSignal): Promise<SourceHistoryLimits> {
  const { data, error } = await api.GET('/api/v1/market-data/sources', {
    ...(signal === undefined ? {} : { signal }),
  })
  if (error) throw error
  return {
    intradayDaysByProvider: new Map(
      data.sources.map((source) => [
        source.provider_id,
        source.limits?.intraday_history_days ?? null,
      ]),
    ),
  }
}

export function useSourceHistoryLimits() {
  return useQuery({
    queryKey: queryKeys.marketSources,
    queryFn: ({ signal }) => fetchSourceHistoryLimits(signal),
    staleTime: 5 * 60_000,
    retry: false,
  })
}

// -- loading older history (M4.77) -------------------------------------------------------------
// The server plans what is missing and queues one job; the worker fetches it. The browser names an
// instrument and a range only. Returns null when the history is stored, otherwise why it is not.
export async function loadHistory(
  params: { instrumentId: string; timeframeSeconds: number; start: string; end: string },
  pause: () => Promise<void> = () => new Promise((resolve) => setTimeout(resolve, 1_000)),
): Promise<string | null> {
  const { data, error } = await api.POST('/api/v1/market-data/backfills', {
    body: {
      instrument_id: params.instrumentId,
      timeframe_seconds: params.timeframeSeconds,
      start: params.start,
      end: params.end,
      session_policy: 'ALL_PROVIDER',
    },
  })
  if (error) throw error
  if (data.status === 'ALREADY_COVERED') return null
  if (data.job_id === null) return data.reason ?? data.notes[0] ?? 'No history is available here.'
  for (let attempt = 0; attempt < 120; attempt += 1) {
    const job = await api.GET('/api/v1/market-data/backfills/{job_id}', {
      params: { path: { job_id: data.job_id } },
    })
    if (job.error) throw job.error
    if (job.data.status === 'succeeded') return null
    if (job.data.status === 'failed' || job.data.status === 'cancelled') {
      return job.data.error_message ?? 'The history could not be loaded.'
    }
    await pause()
  }
  return 'Still loading. Open the chart again in a few minutes.'
}
