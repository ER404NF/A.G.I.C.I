// M5.70-M5.75, M5.150-M5.152, M5.157-M5.160 (05-B7): what the chart takes from the app's own market
// WebSocket. Pure. The chart never talks to a provider and never aggregates: M4 sends finished
// one-minute bars with their revision, and this module decides whether one of them belongs on THIS
// chart (this instrument, this timeframe, a session this chart shows) and turns it into the
// canonical bar the session applies.
import type { MarketEvent, SubscriptionOutcome } from '../../../api/market-socket'
import type { MarketSocketStatus } from '../../../api/market-socket'
import type { CanonicalChartBar, ChartSessionMode } from './chart.types'

const DECIMAL = /^-?\d+(\.\d+)?$/
const NANOSECONDS = /^\d+$/
const NS_PER_SECOND = 1_000_000_000n

// The same filter the bars endpoint applies for each session policy (backend `_SESSION_FILTERS`),
// so a live bar never shows in a series that would not have contained it on a reload.
const SESSIONS_BY_MODE: Readonly<Record<ChartSessionMode, ReadonlySet<string> | null>> = {
  REGULAR_ONLY: new Set(['REGULAR', 'CONTINUOUS_24_7']),
  EXTENDED: new Set(['REGULAR', 'PREMARKET', 'AFTERMARKET', 'CONTINUOUS_24_7']),
  CONTINUOUS: new Set(['CONTINUOUS_24_7']),
  REFERENCE_DAILY: new Set(['DAILY_REFERENCE']),
  ALL_PROVIDER: null, // whatever the source provides, including a session it could not name
}

export interface LiveTarget {
  instrumentId: string
  timeframeSeconds: number
  sessionMode: ChartSessionMode
}

function text(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

// A malformed event is dropped whole (null), never half-read.
export function liveBarFromEvent(event: MarketEvent): CanonicalChartBar | null {
  if (event.type !== 'bar') return null
  const p = event.payload
  const timeframe = p.timeframe_seconds
  const startText = text(p.bar_start_ns)
  const prices = [p.open, p.high, p.low, p.close].map(text)
  const revision = p.revision
  if (typeof timeframe !== 'number' || !Number.isInteger(timeframe) || timeframe <= 0) return null
  if (startText === null || !NANOSECONDS.test(startText)) return null
  if (prices.some((price) => price === null || !DECIMAL.test(price))) return null
  if (typeof revision !== 'number' || !Number.isInteger(revision) || revision < 0) return null
  const volume = text(p.volume)
  if (volume !== null && !DECIMAL.test(volume)) return null
  const [open, high, low, close] = prices as [string, string, string, string]
  const startNs = BigInt(startText)
  return {
    startNs,
    endNs: startNs + BigInt(timeframe) * NS_PER_SECOND,
    open,
    high,
    low,
    close,
    volume,
    revision,
    settlementState: text(p.settlement_state) ?? 'PROVISIONAL',
    buildId: null,
  }
}

// M5.193 / ACC 87, 93: another instrument's event, another timeframe's bar (a 1m bar never enters a
// 15m series) or a session this chart does not show is not for this chart.
export function belongsToChart(event: MarketEvent, target: LiveTarget): boolean {
  if (event.type !== 'bar' || event.instrument_id !== target.instrumentId) return false
  if (event.payload.timeframe_seconds !== target.timeframeSeconds) return false
  const allowed = SESSIONS_BY_MODE[target.sessionMode]
  if (allowed === null) return true
  const kind = text(event.payload.session_kind)
  return kind !== null && allowed.has(kind)
}

// The chart asks for live bars only for an instrument that trades (M5.157, ACC 90).
export function wantsLive(instrumentStatus: string | null): boolean {
  return instrumentStatus === null || instrumentStatus === 'ACTIVE'
}

export interface LiveNotice {
  text: string
  // a state that is simply how this chart works (not a problem) is a badge, with `text` on hover
  badge?: string
}

// What to say about the live feed when it is not simply working. Null when the feed is fine or not
// asked for: the freshness badge says the rest. History stays on screen in every case (M5.158).
export function liveNotice(input: {
  wanted: boolean
  timeframeSeconds: number
  outcome: SubscriptionOutcome | undefined
  status: MarketSocketStatus
  // false for a source whose data may not be kept (currency pairs)
  stored?: boolean
}): LiveNotice | null {
  if (!input.wanted) return { text: 'Live updates are off: this instrument is not active.' }
  if (input.timeframeSeconds !== 60) {
    if (input.stored === false) {
      return {
        text: 'Live updates arrive on the 1m chart. This timeframe shows the prices from when it was opened.',
        badge: 'Live on 1m',
      }
    }
    return {
      text: 'Live updates arrive on the 1m chart. This timeframe shows stored data.',
      badge: 'Stored data · live on 1m',
    }
  }
  if (input.outcome?.status === 'rejected') {
    return { text: `Live updates are unavailable: ${input.outcome.reason}` }
  }
  if (input.status === 'reconnecting') {
    return { text: 'Live feed reconnecting. The history already loaded stays on screen.' }
  }
  return null
}
