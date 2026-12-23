// M5.24-M5.31, M5.163-M5.166: time handling for the chart.
//
// DECISION (M5.164): the chart COORDINATE is the canonical UTC second. Timestamps are never
// shifted into exchange wall-clock time, because a DST fall-back makes two different instants the
// same local time (a duplicate coordinate). Time zones are applied only to LABELS through
// `formatChartTime`, so display can never disagree with, or leak back into, canonical data.
import type { CanonicalChartBar, DisplayTimezoneMode } from './chart.types'

const NS_PER_SECOND = 1_000_000_000n

// M5.24: Lightweight Charts intraday time is Unix SECONDS (not milliseconds). Bar starts of
// 1 minute or more lose nothing by dropping the sub-second part (M5.25).
export function epochNsToChartSeconds(ns: bigint): number {
  return Number(ns / NS_PER_SECOND)
}

// Parses a server nanosecond string (they exceed 2^53, so never through Number).
export function parseEpochNs(value: string): bigint {
  if (!/^\d+$/.test(value))
    throw new RangeError(`not a nanosecond timestamp: ${JSON.stringify(value)}`)
  return BigInt(value)
}

// -- display time zone --------------------------------------------------------------------------
export interface DisplayZoneContext {
  mode: DisplayTimezoneMode
  // IANA zone of the instrument's exchange; null when unknown (falls back to UTC, never a guess).
  exchangeZone: string | null
  // IANA zone of the browser; injectable for tests.
  localZone?: string
}

export function resolveDisplayZone(context: DisplayZoneContext): string {
  if (context.mode === 'UTC') return 'UTC'
  if (context.mode === 'LOCAL') {
    return context.localZone ?? Intl.DateTimeFormat().resolvedOptions().timeZone
  }
  return context.exchangeZone ?? 'UTC'
}

// M5.28 examples. Keyed by the venue MIC; crypto has no venue and is UTC.
const EXCHANGE_ZONES: Readonly<Record<string, string>> = {
  XNAS: 'America/New_York',
  XNYS: 'America/New_York',
  ARCX: 'America/New_York',
  BATS: 'America/New_York',
  IEXG: 'America/New_York',
  XASE: 'America/New_York',
  XIST: 'Europe/Istanbul',
}

export function exchangeZoneFor(mic: string | null, instrumentType: string): string | null {
  if (instrumentType === 'CRYPTO_SPOT_PAIR' || instrumentType === 'FX_SPOT_PAIR') return 'UTC'
  return mic === null ? null : (EXCHANGE_ZONES[mic] ?? null)
}

const formatters = new Map<string, Intl.DateTimeFormat>()

function formatterFor(zone: string, options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const key = `${zone}|${JSON.stringify(options)}`
  let formatter = formatters.get(key)
  if (formatter === undefined) {
    formatter = new Intl.DateTimeFormat('en-GB', { timeZone: zone, hourCycle: 'h23', ...options })
    formatters.set(key, formatter)
  }
  return formatter
}

export type ChartTimeLabel = 'time' | 'date' | 'dateTime'

// The label for a canonical UTC second in the display zone. Formatters are cached per zone; this
// is only called for the labels actually drawn, never for a whole data set (M5.31).
export function formatChartTime(seconds: number, zone: string, label: ChartTimeLabel): string {
  const moment = new Date(seconds * 1000)
  const time = { hour: '2-digit', minute: '2-digit' } as const
  const date = { year: 'numeric', month: '2-digit', day: '2-digit' } as const
  switch (label) {
    case 'time':
      return formatterFor(zone, time).format(moment)
    case 'date':
      return formatterFor(zone, date).format(moment)
    case 'dateTime':
      return formatterFor(zone, { ...date, ...time }).format(moment)
  }
}

// The label under a tick of the time axis: the time of day, or the date where a day begins. Daily
// bars always show the date; "00:00" under every tick would say nothing.
export function formatAxisTick(seconds: number, zone: string, daily: boolean): string {
  const time = formatChartTime(seconds, zone, 'time')
  if (!daily && time !== '00:00') return time
  return formatterFor(zone, { day: 'numeric', month: 'short' }).format(new Date(seconds * 1000))
}

// The calendar date (YYYY-MM-DD) of an instant in a zone, for daily bars (M5.26).
export function businessDayOf(seconds: number, zone: string): string {
  const parts = formatterFor(zone, { year: 'numeric', month: '2-digit', day: '2-digit' })
    .formatToParts(new Date(seconds * 1000))
    .reduce<Record<string, string>>((all, part) => ({ ...all, [part.type]: part.value }), {})
  return `${parts.year}-${parts.month}-${parts.day}`
}

// -- lookup map ---------------------------------------------------------------------------------
export interface ChartBarIdentity {
  canonicalStartNs: bigint
  chartSeconds: number
  revision: number
}

// M5.30: crosshair details come from canonical identity, not from re-parsing label text.
export class ChartTimeIndex {
  private readonly bySeconds = new Map<number, ChartBarIdentity>()

  add(bar: CanonicalChartBar): void {
    const chartSeconds = epochNsToChartSeconds(bar.startNs)
    const existing = this.bySeconds.get(chartSeconds)
    if (existing !== undefined && existing.canonicalStartNs !== bar.startNs) {
      // two different canonical bars on one coordinate cannot happen with UTC seconds and bars
      // of >= 1 minute; if it ever does the data is wrong and must not be drawn quietly
      throw new RangeError(`two bars share chart time ${chartSeconds}`)
    }
    if (existing === undefined || bar.revision >= existing.revision) {
      this.bySeconds.set(chartSeconds, {
        canonicalStartNs: bar.startNs,
        chartSeconds,
        revision: bar.revision,
      })
    }
  }

  lookup(chartSeconds: number): ChartBarIdentity | undefined {
    return this.bySeconds.get(chartSeconds)
  }

  clear(): void {
    this.bySeconds.clear()
  }

  get size(): number {
    return this.bySeconds.size
  }
}
