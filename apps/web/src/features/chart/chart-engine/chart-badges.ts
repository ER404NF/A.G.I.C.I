// M5.52-M5.54, M5.109-M5.115, M5.127 (05-B5): what the status area above the chart says, as plain
// data. Nothing here decides which provider serves data (the server does); it only describes what
// the server reported, and never turns an unknown into a reassuring word.
import type { MarketBarsResult, ChartFreshness } from '../../../services/market-data.service'
import {
  chartDataStatus,
  providerNotice,
  freshnessBadge,
  providerLabel,
  sourceDetails,
  sourceHeadline,
  type ChartDataStatus,
} from './chart-status'
import { timeframeAvailability, type TimeframeAvailability } from './chart-timeframes'
import type { ChartTimeframe } from './chart.types'

// A gap the person should hear about: one that is not just the market being shut or nothing
// trading, and that has not been repaired. A closed market is not a data problem (M5.127).
const EXPECTED_GAP_REASONS: ReadonlySet<string> = new Set(['NO_TRADES_EXPECTED', 'MARKET_CLOSED'])

export function realGapCount(gaps: readonly { reason: string; status: string }[]): number {
  return gaps.filter((gap) => !EXPECTED_GAP_REASONS.has(gap.reason) && gap.status !== 'RESOLVED')
    .length
}

export interface SourceBadge {
  headline: string
  details: string
}

export function sourceBadge(source: MarketBarsResult['source']): SourceBadge | null {
  if (source === null) return null
  return {
    headline: sourceHeadline(source.providerId, source.feedId),
    details: sourceDetails(source.providerId, source.feedId),
  }
}

export interface FreshnessChip {
  text: string
  // the server's own reason, for a tooltip: why it is LIVE, STALE, or a closed market
  reason: string
}

// `lastUpdateText` is the formatted time of the newest value, when the caller has one.
export function freshnessChip(
  freshness: ChartFreshness | null,
  lastUpdateText: string | null = null,
): FreshnessChip | null {
  if (freshness === null) return null
  const label =
    freshness.source === null
      ? ''
      : providerLabel(freshness.source.providerId, freshness.source.feedId)
  return {
    text: freshnessBadge(freshness.freshness, label, lastUpdateText),
    reason: freshness.reason,
  }
}

export interface LifecycleBadge {
  text: string
}

// An instrument that is not active says so, in words, wherever its chart is drawn (M5.115).
export function lifecycleBadge(instrumentStatus: string | null): LifecycleBadge | null {
  if (instrumentStatus === null || instrumentStatus === 'ACTIVE') return null
  const words = instrumentStatus.toLowerCase().replace(/_/g, ' ')
  return { text: `Not active · ${words}` }
}

export interface StatusInputs {
  result: MarketBarsResult | null
  barCount: number
  loading: boolean
  failed: boolean
  instrumentStatus: string | null
  backfillRunning?: boolean
}

// The one banner above a usable chart, or the reason there is nothing to chart. Null while a load
// is in flight or when all is well. A blocking status with nothing to do about it ("no history yet")
// is already the status line's sentence, so it gets no second banner.
export function chartBanner(input: StatusInputs): ChartDataStatus | null {
  if (input.loading) return null
  // a request that failed has no answer to describe: the source did not respond
  if (input.result === null && !input.failed) return null
  const answer = input.result
  if (!input.failed && answer?.notice) return providerNotice(answer.notice, input.barCount)
  const status = chartDataStatus({
    hasSource: answer === null || answer.source !== null,
    unavailableReason: answer?.unavailableReason ?? null,
    barCount: input.barCount,
    backfillRunning: input.backfillRunning ?? false,
    knownGapCount: answer === null ? 0 : realGapCount(answer.coverage.gaps),
    instrumentActive: input.instrumentStatus === null || input.instrumentStatus === 'ACTIVE',
    sourceReachable: !input.failed,
  })
  if (status.code === 'READY') return null
  return status.blocking && status.action === null ? null : status
}

// A timeframe is offered only if the source that serves this instrument can give enough history
// for it. With no knowledge of the source, nothing is disabled (the server still decides).
export function timeframeChoices(
  timeframes: readonly ChartTimeframe[],
  intradayHistoryDays: number | null | undefined,
): Record<ChartTimeframe, TimeframeAvailability> {
  const limit = { intradayHistoryDays: intradayHistoryDays ?? null }
  return Object.fromEntries(
    timeframes.map((timeframe) => [timeframe, timeframeAvailability(timeframe, limit)]),
  ) as Record<ChartTimeframe, TimeframeAvailability>
}
