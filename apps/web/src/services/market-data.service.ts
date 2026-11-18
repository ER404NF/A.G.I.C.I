import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'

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
