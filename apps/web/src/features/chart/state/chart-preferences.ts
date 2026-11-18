// M5.78-M5.79: chart preferences. Non-sensitive choices only (no market values); storage access is
// in the one audited module (`lib/ui-preferences.ts`), this validates the untrusted value.
import { loadChartPreferencesRaw, saveChartPreferencesRaw } from '../../../lib/ui-preferences'
import type {
  ChartPriceScaleMode,
  ChartSessionMode,
  ChartTimeframe,
  DisplayTimezoneMode,
} from '../chart-engine/chart.types'
import { CHART_TIMEFRAMES, parseTimeframe } from '../chart-engine/chart-timeframes'

export type AssetClass = 'EQUITY' | 'CRYPTO' | 'REFERENCE'

export interface ChartPreferencesV1 {
  version: 1
  defaultTimeframe: ChartTimeframe
  scaleMode: ChartPriceScaleMode
  sessionMode: ChartSessionMode
  showVolume: boolean
  displayTimezone: DisplayTimezoneMode
  // Additive to the spec schema: the last timeframe chosen per asset class (M5.78 hierarchy).
  lastTimeframeByClass: Partial<Record<AssetClass, ChartTimeframe>>
}

// M5.78: equity/crypto -> 15m, reference/daily -> 1D. A product choice, easy to change here.
export const DEFAULT_CHART_PREFERENCES: ChartPreferencesV1 = {
  version: 1,
  defaultTimeframe: '15m',
  scaleMode: 'PRICE',
  sessionMode: 'REGULAR_ONLY',
  showVolume: true,
  displayTimezone: 'EXCHANGE',
  lastTimeframeByClass: {},
}

const SCALES: readonly ChartPriceScaleMode[] = ['PRICE', 'LOG', 'PERCENT', 'INDEXED']
const SESSIONS: readonly ChartSessionMode[] = [
  'REGULAR_ONLY',
  'EXTENDED',
  'ALL_PROVIDER',
  'CONTINUOUS',
  'REFERENCE_DAILY',
]
const ZONES: readonly DisplayTimezoneMode[] = ['EXCHANGE', 'LOCAL', 'UTC']
const CLASSES: readonly AssetClass[] = ['EQUITY', 'CRYPTO', 'REFERENCE']

function pick<T extends string>(allowed: readonly T[], value: unknown, fallback: T): T {
  return allowed.includes(value as T) ? (value as T) : fallback
}

// Validates untrusted JSON field by field: a wrong field falls back to its default, an unknown
// field is dropped, a corrupt blob never breaks the chart.
export function parseChartPreferences(raw: unknown): ChartPreferencesV1 {
  const defaults = DEFAULT_CHART_PREFERENCES
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    return { ...defaults, lastTimeframeByClass: {} }
  }
  const candidate = raw as Record<string, unknown>
  if (candidate.version !== 1) return { ...defaults, lastTimeframeByClass: {} }
  const last: Partial<Record<AssetClass, ChartTimeframe>> = {}
  const stored = candidate.lastTimeframeByClass
  if (typeof stored === 'object' && stored !== null && !Array.isArray(stored)) {
    for (const assetClass of CLASSES) {
      const timeframe = parseTimeframe((stored as Record<string, unknown>)[assetClass] as string)
      if (timeframe !== null) last[assetClass] = timeframe
    }
  }
  return {
    version: 1,
    defaultTimeframe: pick(CHART_TIMEFRAMES, candidate.defaultTimeframe, defaults.defaultTimeframe),
    scaleMode: pick(SCALES, candidate.scaleMode, defaults.scaleMode),
    sessionMode: pick(SESSIONS, candidate.sessionMode, defaults.sessionMode),
    showVolume:
      typeof candidate.showVolume === 'boolean' ? candidate.showVolume : defaults.showVolume,
    displayTimezone: pick(ZONES, candidate.displayTimezone, defaults.displayTimezone),
    lastTimeframeByClass: last,
  }
}

export function loadChartPreferences(): ChartPreferencesV1 {
  return parseChartPreferences(loadChartPreferencesRaw())
}

export function updateChartPreferences(
  patch: Partial<Omit<ChartPreferencesV1, 'version'>>,
): ChartPreferencesV1 {
  const next = parseChartPreferences({ ...loadChartPreferences(), ...patch })
  saveChartPreferencesRaw(next)
  return next
}

export function assetClassOf(instrumentType: string): AssetClass {
  if (instrumentType === 'CRYPTO_SPOT_PAIR') return 'CRYPTO'
  if (instrumentType === 'FX_REFERENCE_PAIR' || instrumentType.startsWith('TREASURY')) {
    return 'REFERENCE'
  }
  return 'EQUITY'
}

// M5.78: explicit route value, then the last one used for this asset class, then the default
// (reference series are always daily).
export function resolveTimeframe(
  routeTimeframe: ChartTimeframe | null,
  assetClass: AssetClass,
  preferences: ChartPreferencesV1,
): ChartTimeframe {
  if (routeTimeframe !== null) return routeTimeframe
  if (assetClass === 'REFERENCE') return '1D'
  return preferences.lastTimeframeByClass[assetClass] ?? preferences.defaultTimeframe
}

// Remember a timeframe the user picked for its asset class.
export function rememberTimeframe(
  assetClass: AssetClass,
  timeframe: ChartTimeframe,
): ChartPreferencesV1 {
  const current = loadChartPreferences()
  return updateChartPreferences({
    lastTimeframeByClass: { ...current.lastTimeframeByClass, [assetClass]: timeframe },
  })
}
