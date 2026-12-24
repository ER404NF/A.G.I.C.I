// ADR-0105: the browser's side of physical exposure. Everything goes to this computer's own server.
// Names of holdings and owners travel in request bodies only, never in an address.
import { useMutation, useQuery, useQueryClient, keepPreviousData } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import type { components } from '../api/schema'

type Schemas = components['schemas']
export type ExposureStatus = Schemas['ExposureStatusOut']
export type ExposureEvent = Schemas['ExposureEventOut']
export type Exposure = Schemas['ExposureOut']
export type ExposureSite = Schemas['ExposureSiteOut']
export type ExposureShapes = Schemas['ExposureMapOut']
export type Holding = Schemas['ExposureHoldingOut']
export type OwnerName = Schemas['ExposureOwnerOut']
export type HoldingsImport = Schemas['ExposureImportOut']
export type Evidence = Schemas['Evidence']
export type EventKind = ExposureEvent['kind']

export interface ViewChoice {
  asOf: string | null
  year: number | null
  footprintId: string | null
  minimum: number | null
  holdingsThen: boolean
}

const ROOT = 'exposure'

function unwrap<T>(result: { data?: T; error?: unknown }): T {
  if (result.data === undefined) throw new ApiRequestError(normalizeApiError(result.error))
  return result.data
}

function check(result: { error?: unknown }): void {
  if (result.error !== undefined) throw new ApiRequestError(normalizeApiError(result.error))
}

export function errorText(error: unknown): string {
  return error instanceof ApiRequestError ? error.message : 'Something went wrong. Try again.'
}

function viewQuery(choice: ViewChoice) {
  return {
    ...(choice.asOf ? { as_of: choice.asOf } : {}),
    ...(choice.year !== null ? { year: choice.year } : {}),
    ...(choice.footprintId ? { footprint_id: choice.footprintId } : {}),
    ...(choice.minimum !== null ? { minimum: choice.minimum } : {}),
    holdings: choice.holdingsThen ? ('then' as const) : ('current' as const),
  }
}

export function isBusy(status: ExposureStatus): boolean {
  return (
    status.sources.some((source) => source.running) ||
    status.requests.some((r) => r.state === 'WAITING' || r.state === 'RUNNING')
  )
}

export function useExposureStatus() {
  return useQuery({
    queryKey: [ROOT, 'status'],
    queryFn: async () => unwrap(await api.GET('/api/v1/exposure/status')),
    refetchInterval: (query) => (query.state.data && isBusy(query.state.data) ? 2_000 : 30_000),
  })
}

export function useExposureEvents(asOf: string | null, enabled: boolean) {
  return useQuery({
    queryKey: [ROOT, 'events', asOf],
    enabled,
    refetchInterval: asOf ? false : 60_000,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/exposure/events', {
          params: { query: { limit: 200, ...(asOf ? { as_of: asOf } : {}) } },
        }),
      ).events,
  })
}

export function useExposure(eventId: string, choice: ViewChoice) {
  return useQuery({
    queryKey: [ROOT, 'event', eventId, choice],
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/exposure/events/{event_id}', {
          params: { path: { event_id: eventId }, query: viewQuery(choice) },
        }),
      ),
  })
}

export function useShapes(footprintId: string | null) {
  return useQuery({
    queryKey: [ROOT, 'map', footprintId],
    enabled: footprintId !== null,
    staleTime: Infinity, // a saved map never changes
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/exposure/footprints/{footprint_id}/map', {
          params: { path: { footprint_id: footprintId as string } },
        }),
      ),
  })
}

export function useHoldings() {
  return useQuery({
    queryKey: [ROOT, 'holdings'],
    queryFn: async () => unwrap(await api.GET('/api/v1/exposure/holdings')).holdings,
  })
}

export function useSuggestions(holdingId: string, enabled: boolean) {
  return useQuery({
    queryKey: [ROOT, 'suggestions', holdingId],
    enabled,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/exposure/holdings/{holding_id}/suggestions', {
          params: { path: { holding_id: holdingId } },
        }),
      ).owners,
  })
}

export async function searchOwners(text: string): Promise<OwnerName[]> {
  return unwrap(await api.POST('/api/v1/exposure/owners/search', { body: { text } })).owners
}

export async function fetchReport(
  eventId: string,
  choice: ViewChoice,
  kind: 'report' | 'sites',
): Promise<Blob> {
  const options = {
    params: { path: { event_id: eventId }, query: viewQuery(choice) },
    parseAs: 'blob' as const,
  }
  const result =
    kind === 'report'
      ? await api.GET('/api/v1/exposure/events/{event_id}/report', options)
      : await api.GET('/api/v1/exposure/events/{event_id}/sites.csv', options)
  return unwrap(result) as Blob
}

// Every change can alter every answer on the page, so all of it is asked for again.
function useChange<Input, Output>(change: (input: Input) => Promise<Output>) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: change,
    onSuccess: () => client.invalidateQueries({ queryKey: [ROOT] }),
  })
}

export function useSwitch() {
  return useChange(async (enabled: boolean) =>
    check(await api.PUT('/api/v1/exposure/enabled', { body: { enabled } })),
  )
}

export function useCheckNow() {
  return useChange(async () => check(await api.POST('/api/v1/exposure/check-now')))
}

export function useAskEarthquake() {
  return useChange(async (id: string) =>
    unwrap(await api.POST('/api/v1/exposure/requests/earthquake', { body: { usgs_event_id: id } })),
  )
}

export function useAskYear() {
  return useChange(async (year: number) =>
    unwrap(await api.POST('/api/v1/exposure/requests/facility-year', { body: { year } })),
  )
}

export function useAddHolding() {
  return useChange(async (body: { name: string; ticker: string | null; weight: string | null }) =>
    check(await api.POST('/api/v1/exposure/holdings', { body })),
  )
}

export function useRemoveHolding() {
  return useChange(async (id: string) =>
    check(
      await api.DELETE('/api/v1/exposure/holdings/{holding_id}', {
        params: { path: { holding_id: id } },
      }),
    ),
  )
}

export function useImportHoldings() {
  return useChange(async (body: { content: string; apply: boolean }) =>
    unwrap(await api.POST('/api/v1/exposure/holdings/import', { body })),
  )
}

export function useDecideMatch() {
  return useChange(async (body: Schemas['ExposureMatchDecision']) =>
    check(await api.POST('/api/v1/exposure/matches', { body })),
  )
}

export function useUndoMatch() {
  return useChange(async (id: string) =>
    check(
      await api.POST('/api/v1/exposure/matches/{match_id}/undo', {
        params: { path: { match_id: id } },
      }),
    ),
  )
}
