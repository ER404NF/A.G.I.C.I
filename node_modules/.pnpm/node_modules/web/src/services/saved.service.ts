import { useQuery } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'
import { LONG_NAME_FIXTURE_GROUPS, POPULATED_FIXTURE_GROUPS } from '../pages/home/home.fixtures'

// M2.23 contracts. Identity metadata ONLY — no price, change, volume,
// indicator or P/L field exists on these types, so the UI cannot display an
// invented market value (M2.22, M2.55).
export interface SavedInstrumentPreview {
  instrumentId: string
  symbol: string
  displayName: string
  assetClass: 'equity' | 'etf' | 'fx' | 'crypto' | 'fund' | 'bond' | 'other'
  // Anything other than ACTIVE is shown as a lifecycle warning, never hidden (M3.12.7).
  status?: string
}

export interface SavedGroupSummary {
  id: string
  name: string
  instrumentCount: number
  preview: SavedInstrumentPreview[]
}

// M2.20
export type HomeSavedState =
  | { kind: 'loading' }
  | { kind: 'empty' }
  | { kind: 'error' }
  | { kind: 'populated'; groups: SavedGroupSummary[]; totalGroups: number }

// Production reads the user's real watchlists (M3.12). A DEV build may opt in
// to a populated fixture with `?fixture=populated|long` so layout can be
// exercised (M2.1, M2.100); the choice is captured once at startup so it
// survives in-app navigation, and it never applies to a production build.
type FixtureMode = 'live' | 'populated' | 'long'
let fixtureMode: FixtureMode = 'live'

export function captureFixtureMode(search: string, isDev: boolean = import.meta.env.DEV): void {
  const requested = new URLSearchParams(search).get('fixture')
  fixtureMode = isDev && (requested === 'populated' || requested === 'long') ? requested : 'live'
}

export function setFixtureModeForTests(mode: FixtureMode): void {
  fixtureMode = mode
}

export function assetClassOf(instrumentType: string): SavedInstrumentPreview['assetClass'] {
  if (instrumentType === 'ETF' || instrumentType === 'ETN') return 'etf'
  if (instrumentType.startsWith('EQUITY') || instrumentType === 'ADR' || instrumentType === 'GDR')
    return 'equity'
  if (instrumentType.startsWith('FX_')) return 'fx'
  if (instrumentType.startsWith('CRYPTO')) return 'crypto'
  if (instrumentType.includes('FUND')) return 'fund'
  if (instrumentType.startsWith('TREASURY') || instrumentType.includes('BOND')) return 'bond'
  return 'other'
}

type WatchlistListBody = components['schemas']['WatchlistList']

// How many groups/rows the shell needs: the sidebar lists a few rows per group and
// Home shows at most 3 groups (M2.22). Detail is only fetched for the groups shown.
const MAX_GROUPS_LOADED = 12

export async function fetchHomeSavedState(): Promise<HomeSavedState> {
  if (fixtureMode === 'populated') {
    return {
      kind: 'populated',
      groups: POPULATED_FIXTURE_GROUPS,
      totalGroups: POPULATED_FIXTURE_GROUPS.length,
    }
  }
  if (fixtureMode === 'long') {
    return {
      kind: 'populated',
      groups: LONG_NAME_FIXTURE_GROUPS,
      totalGroups: LONG_NAME_FIXTURE_GROUPS.length,
    }
  }

  // The generated type has no error body for a list call, so read it as `unknown`
  // before narrowing on the data.
  const { data: listedData, error: listedError }: { data?: WatchlistListBody; error?: unknown } =
    await api.GET('/api/v1/watchlists')
  if (listedError || !listedData) throw new ApiRequestError(normalizeApiError(listedError))
  const summaries = listedData.watchlists.slice(0, MAX_GROUPS_LOADED)
  if (summaries.length === 0) return { kind: 'empty' }

  const groups = await Promise.all(
    summaries.map(async (summary): Promise<SavedGroupSummary> => {
      const detail = await api.GET('/api/v1/watchlists/{watchlist_id}', {
        params: { path: { watchlist_id: summary.watchlist_id } },
      })
      if (detail.error || !detail.data) throw new ApiRequestError(normalizeApiError(detail.error))
      return {
        id: summary.watchlist_id,
        name: summary.name,
        instrumentCount: summary.item_count,
        preview: detail.data.items.slice(0, 5).map((item) => ({
          instrumentId: item.instrument_id,
          symbol: item.symbol,
          displayName: item.name,
          assetClass: assetClassOf(item.instrument_type),
          status: item.lifecycle_status,
        })),
      }
    }),
  )
  // Lists exist but all are empty: the truthful Home is still the "nothing saved" one.
  return groups.every((group) => group.instrumentCount === 0)
    ? { kind: 'empty' }
    : { kind: 'populated', groups, totalGroups: listedData.watchlists.length }
}

export function useHomeSavedState(): HomeSavedState {
  const query = useQuery({
    queryKey: queryKeys.homeSavedSummary,
    queryFn: fetchHomeSavedState,
  })
  if (query.isError) return { kind: 'error' }
  return query.data ?? { kind: 'loading' }
}
