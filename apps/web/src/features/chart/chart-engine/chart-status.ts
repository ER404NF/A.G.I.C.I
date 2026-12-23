// M5.52-M5.54, M5.109-M5.115: the words the chart shows about its data. Pure functions so the copy
// is precise, testable and identical everywhere. Nothing here decides which provider serves data:
// that is the server's job (M4 resolver); this only describes what the server reported.

// -- provider / feed labels ---------------------------------------------------------------------
export function providerLabel(providerId: string, feedId: string | null): string {
  switch (providerId) {
    case 'alpaca':
      return feedId === 'iex' ? 'IEX' : 'Alpaca'
    case 'coinbase_exchange':
      return 'Coinbase'
    case 'bitstamp':
      return 'Bitstamp'
    case 'tiingo':
      return 'Tiingo'
    case 'yahoo_yfinance':
      return 'Yahoo'
    case 'borsa_istanbul_import':
      return 'Borsa Istanbul'
    case 'ecb':
      return 'ECB'
    case 'us_treasury':
      return 'U.S. Treasury'
    default:
      return providerId
  }
}

// The header line naming the source (M5.54, M5.113): what it is, not what it might be.
export function sourceHeadline(providerId: string, feedId: string | null): string {
  switch (providerId) {
    case 'alpaca':
      return feedId === 'iex' ? 'IEX via Alpaca' : 'Alpaca'
    case 'coinbase_exchange':
      return 'Coinbase Exchange'
    case 'bitstamp':
      return 'Bitstamp'
    case 'tiingo':
      return 'Tiingo'
    case 'yahoo_yfinance':
      return 'Yahoo Finance research data · delayed/unofficial' // M5.112: never mistaken for exchange data
    case 'borsa_istanbul_import':
      return 'Borsa Istanbul · official delayed data (manual import)'
    case 'ecb':
      return 'ECB reference rate'
    case 'us_treasury':
      return 'U.S. Treasury reference rate'
    default:
      return providerId
  }
}

// The tooltip detail behind the headline.
export function sourceDetails(providerId: string, feedId: string | null): string {
  switch (providerId) {
    case 'alpaca':
      return feedId === 'iex'
        ? 'Free IEX feed; not consolidated U.S. SIP coverage.'
        : 'Alpaca market data.'
    case 'coinbase_exchange':
      return 'Coinbase Exchange public market data; covers Coinbase order books only.'
    case 'bitstamp':
      return 'Bitstamp public market data; covers Bitstamp order books only.'
    case 'tiingo':
      return 'Data sourced by Tiingo, with your own token.'
    case 'yahoo_yfinance':
      return 'Unofficial personal-use data from Yahoo Finance. Delayed, may be incomplete, and is not official Borsa Istanbul data.'
    case 'borsa_istanbul_import':
      return 'Official Borsa Istanbul data imported manually; delayed.'
    case 'ecb':
    case 'us_treasury':
      return 'Dated reference values, not tradable quotes.'
    default:
      return 'Source details are not available.'
  }
}

// -- freshness badge (mirrors backend `freshness_label`) ----------------------------------------
export type Freshness =
  'LIVE' | 'NEAR_LIVE' | 'DELAYED' | 'REFERENCE_DAILY' | 'STALE' | 'OFFLINE' | 'UNKNOWN'

export function freshnessBadge(
  freshness: Freshness,
  label: string,
  lastUpdate: string | null = null,
): string {
  switch (freshness) {
    case 'OFFLINE':
      return lastUpdate ? `OFFLINE · last update ${lastUpdate}` : 'OFFLINE'
    case 'REFERENCE_DAILY':
      return `REFERENCE · ${label}`
    case 'UNKNOWN':
      return 'NO DATA'
    case 'STALE':
      return `STALE · ${label}${lastUpdate ? ` · last update ${lastUpdate}` : ''}`
    case 'NEAR_LIVE':
      return `NEAR LIVE · ${label}`
    default:
      return `${freshness} · ${label}`
  }
}

// -- data status / error copy (M5.109-M5.111) ---------------------------------------------------
export type ChartDataStatusCode =
  | 'PROVIDER_NOTICE'
  | 'READY'
  | 'NO_MARKET_DATA_SOURCE'
  | 'SOURCE_NOT_CONFIGURED'
  | 'SOURCE_UNAVAILABLE'
  | 'NO_HISTORY_FOR_RANGE'
  | 'BACKFILL_RUNNING'
  | 'KNOWN_GAPS'
  | 'INSTRUMENT_INACTIVE'

export type ChartAction = 'VIEW_DATA_SOURCES' | 'OPEN_SETUP' | 'RETRY' | null

export interface ChartDataStatus {
  code: ChartDataStatusCode
  message: string
  action: ChartAction
  // A blocking status replaces the chart body; a non-blocking one is a banner over a usable chart
  // (M5.109: never cover a usable chart with a full-screen spinner).
  blocking: boolean
}

export interface ChartDataStatusInput {
  hasSource: boolean
  unavailableReason: string | null
  barCount: number
  backfillRunning: boolean
  knownGapCount: number
  instrumentActive: boolean
  sourceReachable: boolean // false: the source is configured but not answering
}

// The API gives a reason as text, not a code; these are the phrases the backend uses today. An
// unrecognised reason falls back to the generic no-source copy rather than a raw server string.
export type NoSourceCode =
  'NO_MARKET_DATA_SOURCE' | 'SOURCE_NOT_CONFIGURED' | 'NO_HISTORY_FOR_RANGE'

export function classifyUnavailableReason(reason: string | null): NoSourceCode {
  if (reason === null) return 'NO_MARKET_DATA_SOURCE'
  if (/not configured/i.test(reason)) return 'SOURCE_NOT_CONFIGURED'
  if (/are stored for this instrument yet/i.test(reason)) return 'NO_HISTORY_FOR_RANGE'
  return 'NO_MARKET_DATA_SOURCE'
}

const COPY: Record<
  Exclude<ChartDataStatusCode, 'READY' | 'KNOWN_GAPS' | 'PROVIDER_NOTICE'>,
  ChartDataStatus
> = {
  NO_MARKET_DATA_SOURCE: {
    code: 'NO_MARKET_DATA_SOURCE',
    message: 'No chart data source is configured for this instrument.',
    action: 'VIEW_DATA_SOURCES',
    blocking: true,
  },
  SOURCE_NOT_CONFIGURED: {
    code: 'SOURCE_NOT_CONFIGURED',
    message: 'The data source for this instrument needs credentials before it can show a chart.',
    action: 'VIEW_DATA_SOURCES',
    blocking: true,
  },
  SOURCE_UNAVAILABLE: {
    code: 'SOURCE_UNAVAILABLE',
    message: 'The data source is not responding right now. Stored history is shown when available.',
    action: 'RETRY',
    blocking: true,
  },
  NO_HISTORY_FOR_RANGE: {
    code: 'NO_HISTORY_FOR_RANGE',
    message: 'No history is stored for this range yet.',
    action: null,
    blocking: true,
  },
  BACKFILL_RUNNING: {
    code: 'BACKFILL_RUNNING',
    message: 'Loading older history…',
    action: null,
    blocking: false,
  },
  INSTRUMENT_INACTIVE: {
    code: 'INSTRUMENT_INACTIVE',
    message: 'This instrument is no longer active. Live updates are not available.',
    action: null,
    blocking: false,
  },
}

export function chartDataStatus(input: ChartDataStatusInput): ChartDataStatus {
  if (!input.hasSource) return COPY[classifyUnavailableReason(input.unavailableReason)]
  if (input.barCount === 0) {
    if (input.backfillRunning) return { ...COPY.BACKFILL_RUNNING, blocking: true } // first load: skeleton
    if (!input.sourceReachable) return COPY.SOURCE_UNAVAILABLE
    return COPY.NO_HISTORY_FOR_RANGE
  }
  // usable chart: the most important thing to add as a banner, never a replacement
  if (!input.instrumentActive) return COPY.INSTRUMENT_INACTIVE
  if (input.backfillRunning) return COPY.BACKFILL_RUNNING
  if (input.knownGapCount > 0) {
    return {
      code: 'KNOWN_GAPS',
      message: `Data gap: ${input.knownGapCount} missing ${input.knownGapCount === 1 ? 'interval' : 'intervals'}`,
      action: null,
      blocking: false,
    }
  }
  return { code: 'READY', message: '', action: null, blocking: false }
}

const NOTICE_ACTIONS: Readonly<Record<string, ChartAction>> = {
  TOKEN_REJECTED: 'OPEN_SETUP',
  LIMIT_REACHED: 'RETRY',
  NO_CONNECTION: 'RETRY',
  SOURCE_ERROR: 'RETRY',
}

// The server's own sentence about the provider's answer (a refused token, a closed market). It is
// more exact than anything worked out here, so it comes first, with or without candles.
export function providerNotice(
  notice: { code: string; message: string },
  barCount: number,
): ChartDataStatus {
  return {
    code: 'PROVIDER_NOTICE',
    message: notice.message,
    action: NOTICE_ACTIONS[notice.code] ?? null,
    blocking: barCount === 0,
  }
}

// M5.114: a normal current-minute update is silent; only a settled historical bar being revised
// while visible is worth a subtle note.
export function shouldShowRevisionNote(decision: string, settlementState: string): boolean {
  return decision === 'update-historical' && settlementState !== 'PROVISIONAL'
}
