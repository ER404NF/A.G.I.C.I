// M5.77: bookmarkable chart choices in the URL: `?tf=15m&session=regular&scale=normal`. The
// viewport is never put in the URL. Unknown or malformed values are ignored (the caller then falls
// back through the preference hierarchy), never trusted.
import type {
  ChartPriceScaleMode,
  ChartSessionMode,
  ChartTimeframe,
} from '../chart-engine/chart.types'
import { parseTimeframe } from '../chart-engine/chart-timeframes'

const SESSION_BY_QUERY: Readonly<Record<string, ChartSessionMode>> = {
  regular: 'REGULAR_ONLY',
  extended: 'EXTENDED',
  all: 'ALL_PROVIDER',
  continuous: 'CONTINUOUS',
  daily: 'REFERENCE_DAILY',
}

const SCALE_BY_QUERY: Readonly<Record<string, ChartPriceScaleMode>> = {
  normal: 'PRICE',
  log: 'LOG',
  percent: 'PERCENT',
  indexed: 'INDEXED',
}

function invert<T extends string>(map: Readonly<Record<string, T>>): Readonly<Record<T, string>> {
  return Object.fromEntries(Object.entries(map).map(([key, value]) => [value, key])) as Record<
    T,
    string
  >
}

const QUERY_BY_SESSION = invert(SESSION_BY_QUERY)
const QUERY_BY_SCALE = invert(SCALE_BY_QUERY)

export interface ChartRouteState {
  timeframe: ChartTimeframe | null
  session: ChartSessionMode | null
  scale: ChartPriceScaleMode | null
}

export function parseChartQuery(search: URLSearchParams | string): ChartRouteState {
  const params = typeof search === 'string' ? new URLSearchParams(search) : search
  const session = params.get('session')
  const scale = params.get('scale')
  return {
    timeframe: parseTimeframe(params.get('tf')),
    session: session === null ? null : (SESSION_BY_QUERY[session] ?? null),
    scale: scale === null ? null : (SCALE_BY_QUERY[scale] ?? null),
  }
}

// Only the explicit choices are written; defaults stay out of the URL so it stays short.
export function buildChartQuery(state: Partial<ChartRouteState>): string {
  const params = new URLSearchParams()
  if (state.timeframe) params.set('tf', state.timeframe)
  if (state.session) params.set('session', QUERY_BY_SESSION[state.session])
  if (state.scale) params.set('scale', QUERY_BY_SCALE[state.scale])
  const text = params.toString()
  return text === '' ? '' : `?${text}`
}
