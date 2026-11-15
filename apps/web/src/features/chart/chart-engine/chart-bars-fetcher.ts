// M5.36-M5.38, M5.44: turns the session's "give me bars" request into an M4 market-data request and
// back. The browser sends an instrument, a timeframe and a time range ONLY; the server picks the
// provider (M4). No provider, feed or URL ever comes from here.
import type { MarketBarsParams, MarketBarsResult } from '../../../services/market-data.service'
import { toCanonicalChartBar } from '../adapters/bar-to-lwc'
import type { BarsPage, BarsRequest, FetchBars } from './chart-session'
import { DEFAULT_HISTORY_CALENDAR_DAYS, TIMEFRAME_SECONDS } from './chart-timeframes'

const NS_PER_MS = 1_000_000n
const DAY_MS = 86_400_000

export type MarketBarsGetter = (
  params: MarketBarsParams,
  signal: AbortSignal,
) => Promise<MarketBarsResult>

export interface FetcherOptions {
  get: MarketBarsGetter
  now?: () => number
  // The latest server answer, for the UI (source, unavailable reason, coverage).
  onResult?: (result: MarketBarsResult, request: BarsRequest) => void
}

function nsToIso(ns: bigint): string {
  return new Date(Number(ns / NS_PER_MS)).toISOString()
}

// The default first window is per timeframe (M5.38); a history page is the window the loader gave.
export function requestParams(
  request: BarsRequest,
  now: number,
): { params: MarketBarsParams; start: bigint } {
  const { identity, window } = request
  const seconds = TIMEFRAME_SECONDS[identity.timeframe]
  let startNs: bigint
  let endMs: number
  if (window === null) {
    // end is exclusive: round the current time UP to a whole bar so the forming bar is included
    const barMs = seconds * 1000
    endMs = Math.ceil((now + 1) / barMs) * barMs
    startNs = BigInt(endMs - DEFAULT_HISTORY_CALENDAR_DAYS[identity.timeframe] * DAY_MS) * NS_PER_MS
  } else {
    startNs = window.startNs
    endMs = Number(window.endNs / NS_PER_MS)
  }
  return {
    start: startNs,
    params: {
      instrumentId: identity.instrumentId,
      timeframeSeconds: seconds,
      start: nsToIso(startNs),
      end: new Date(endMs).toISOString(),
      sessionPolicy: identity.session,
    },
  }
}

export function createFetchBars(options: FetcherOptions): FetchBars {
  const now = options.now ?? Date.now
  return async (request): Promise<BarsPage> => {
    const { params, start } = requestParams(request, now())
    const result = await options.get(params, request.signal)
    options.onResult?.(result, request)
    const bars = result.bars.map((bar) => toCanonicalChartBar(bar))
    const earliestCovered = result.coverage.covered
      .map((interval) => BigInt(interval.startNs))
      .reduce<bigint | null>((min, value) => (min === null || value < min ? value : min), null)
    // Nothing more exists further back when the source has no data at all, returned nothing for
    // this window, or its earliest covered time is not before the window's start.
    const reachedCoverageStart =
      result.unavailableReason !== null ||
      bars.length === 0 ||
      (earliestCovered !== null && earliestCovered >= start)
    return { bars, reachedCoverageStart }
  }
}
