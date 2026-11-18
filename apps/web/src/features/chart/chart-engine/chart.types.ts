// Library-independent chart types (M5.12, M5.33). Nothing in this folder imports the chart
// library: `chart-engine` code is pure so it can be tested without a canvas, and the library-facing
// controller (which needs `lightweight-charts`, not installed yet) plugs in behind it.

export type ChartTimeframe = '1m' | '5m' | '15m' | '30m' | '1h' | '4h' | '1D'

// Names match the backend `SessionPolicy` so the value can be sent to M4 as it is.
export type ChartSessionMode =
  'REGULAR_ONLY' | 'EXTENDED' | 'ALL_PROVIDER' | 'CONTINUOUS' | 'REFERENCE_DAILY'

export type ChartPriceScaleMode = 'PRICE' | 'LOG' | 'PERCENT' | 'INDEXED'

export type DisplayTimezoneMode = 'EXCHANGE' | 'LOCAL' | 'UTC'

// One bar as the chart layer sees it. Prices/volume stay exact decimal strings; the nanosecond
// bar start is a bigint (it exceeds 2^53) and is the bar's identity. Conversion to chart numbers
// happens only in `adapters/`.
export interface CanonicalChartBar {
  startNs: bigint
  endNs: bigint
  open: string
  high: string
  low: string
  close: string
  volume: string | null // null = the source did not report it (never 0)
  revision: number
  settlementState: string
  // Lineage identifier from M4 (`market_data_build_id`); null until the API provides it.
  buildId: string | null
}

export type ChartLifecycleState =
  | 'UNINITIALIZED'
  | 'MOUNTED_EMPTY'
  | 'LOADING_INITIAL'
  | 'READY_LIVE'
  | 'READY_HISTORICAL'
  | 'READY_REFERENCE'
  | 'PARTIAL_WITH_GAPS'
  | 'SOURCE_DEGRADED'
  | 'ERROR'
  | 'DESTROYED'

export type ChartDataRequestState =
  | 'INITIAL_LOADING'
  | 'IDLE'
  | 'PREPENDING_HISTORY'
  | 'SWITCHING_TIMEFRAME'
  | 'SWITCHING_INSTRUMENT'
  | 'REFRESHING_LINEAGE'
  | 'ERROR'

export type FollowState = 'FOLLOW_LIVE' | 'HISTORICAL_VIEW'
