// M7.83-M7.89: the browser's side of the drawings API. The list is fetched per instrument and kept in
// the query cache; every write updates the cache at once (optimistic) and is confirmed or rolled back
// by the server's answer. Drawings are stored as market coordinates only (time + exact price), so a
// re-fetch redraws them exactly on any zoom or timeframe.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useState } from 'react'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'
import type { DrawingAnchor, DrawingStyle } from '../features/drawings/drawing.types'
import {
  anchorToDto,
  fromDto,
  toCreateBody,
  type CreateInput,
  type PersistedDrawing,
} from '../features/drawings/drawing-mapper'
import { ownedBy } from '../features/drawings/drawing-visibility'

type PatchBody = components['schemas']['DrawingPatch']

export function isDrawingConflict(error: unknown): boolean {
  return error instanceof ApiRequestError && error.shape.code === 'DRAWING_VERSION_CONFLICT'
}

// A drawing this client does not know (a newer tool or scope) is skipped, never guessed at.
export async function listDrawings(
  instrumentId: string,
  layoutId: string | null,
  chartSlotId: string | null,
  signal?: AbortSignal,
): Promise<PersistedDrawing[]> {
  const { data, error } = await api.GET('/api/v1/drawings', {
    params: {
      query: {
        instrument_id: instrumentId,
        ...(layoutId === null ? {} : { layout_id: layoutId }),
        ...(chartSlotId === null ? {} : { chart_slot_id: chartSlotId }),
      },
    },
    ...(signal === undefined ? {} : { signal }),
  })
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data.drawings.flatMap((dto) => {
    const mapped = fromDto(dto)
    return mapped === null || !belongsToView(mapped, instrumentId, layoutId, chartSlotId)
      ? []
      : [mapped]
  })
}

// The list endpoint already applies this predicate. Repeating it at the trust boundary protects the
// cache from a stale/misrouted response and is essential for GET-one reactions to cross-tab events.
function belongsToView(
  persisted: PersistedDrawing,
  instrumentId: string,
  layoutId: string | null,
  chartSlotId: string | null,
): boolean {
  return ownedBy(
    {
      scope: persisted.scope,
      instrumentId: persisted.instrumentId,
      layoutId: persisted.layoutId,
      chartId: persisted.chartSlotId,
      paneRole: persisted.drawing.anchors[0]?.paneRole ?? 'PRICE',
    },
    { instrumentId, layoutId, chartId: chartSlotId },
  )
}

export async function createDrawing(input: CreateInput): Promise<PersistedDrawing> {
  const { data, error } = await api.POST('/api/v1/drawings', { body: toCreateBody(input) })
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  const mapped = fromDto(data)
  if (mapped === null) throw new Error('the server returned a drawing this client cannot read')
  return mapped
}

// Only the fields a caller names are sent; an omitted field is left alone by the server.
export interface DrawingChanges {
  anchors?: DrawingAnchor[]
  geometryOptions?: Record<string, unknown>
  style?: DrawingStyle
  text?: string | null
  locked?: boolean
  hidden?: boolean
  zIndex?: number
}

function toPatchBody(expectedVersion: number, changes: DrawingChanges): PatchBody {
  const body: PatchBody = { expected_version: expectedVersion }
  if (changes.anchors !== undefined) body.anchors = changes.anchors.map(anchorToDto)
  if (changes.geometryOptions !== undefined) body.geometry_options = changes.geometryOptions
  if (changes.style !== undefined) body.style = changes.style
  if (changes.text !== undefined) body.text = changes.text
  if (changes.locked !== undefined) body.locked = changes.locked
  if (changes.hidden !== undefined) body.hidden = changes.hidden
  if (changes.zIndex !== undefined) body.z_index = changes.zIndex
  return body
}

export async function updateDrawing(
  drawingId: string,
  expectedVersion: number,
  changes: DrawingChanges,
): Promise<PersistedDrawing> {
  const { data, error } = await api.PATCH('/api/v1/drawings/{drawing_id}', {
    params: { path: { drawing_id: drawingId } },
    body: toPatchBody(expectedVersion, changes),
  })
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  const mapped = fromDto(data)
  if (mapped === null) throw new Error('the server returned a drawing this client cannot read')
  return mapped
}

export async function deleteDrawing(drawingId: string, expectedVersion: number): Promise<void> {
  const { response, error } = await api.DELETE('/api/v1/drawings/{drawing_id}', {
    params: { path: { drawing_id: drawingId }, query: { expected_version: expectedVersion } },
  })
  if (!response.ok) throw new ApiRequestError(normalizeApiError(error))
}

// M7.87: fetches the canonical copy of one drawing — used to react to a `drawing.changed` WS event,
// never to a direct user action. `null` means the server no longer has it (a 404: it was deleted,
// possibly by the very event this is answering), distinct from a thrown error (a real failure, left
// for the caller to decide, since a background sync refetch has no user-facing action to fail).
export async function getDrawing(drawingId: string): Promise<PersistedDrawing | null> {
  const { data, error, response } = await api.GET('/api/v1/drawings/{drawing_id}', {
    params: { path: { drawing_id: drawingId } },
  })
  if (!data) {
    if (response.status === 404) return null
    throw new ApiRequestError(normalizeApiError(error))
  }
  return fromDto(data)
}

// Exported for direct testing: the version-prediction below (M7.87) is a plain value computation,
// easiest to pin down without any hook, network mock or timing involved at all.
export function withChanges(
  persisted: PersistedDrawing,
  changes: DrawingChanges,
): PersistedDrawing {
  const drawing = { ...persisted.drawing }
  if (changes.anchors !== undefined) drawing.anchors = changes.anchors
  const geometryOptions = changes.geometryOptions ?? persisted.geometryOptions
  if (changes.style !== undefined) drawing.style = changes.style
  if (changes.text !== undefined) drawing.text = changes.text
  if (changes.locked !== undefined) drawing.locked = changes.locked
  if (changes.hidden !== undefined) drawing.hidden = changes.hidden
  if (changes.zIndex !== undefined) drawing.zIndex = changes.zIndex
  // M7.84, M7.87: the server always bumps the version by exactly 1 on a successful PATCH
  // (`row.version += 1`), so predicting it here — before the request even goes out — closes a real
  // race: the server announces `drawing.changed` to this same tab's OWN socket as part of the SAME
  // request that saves it, and that WS message can reach the browser before the PATCH's own HTTP
  // response does. Without this, `decideSyncAction` would see the echo as "newer than what I hold"
  // (since the optimistic write hadn't bumped the version yet) and wrongly treat our own save as a
  // remote change — invalidating the undo entry the very same save was about to create. Predicting
  // the version here means the echo is already recognized as "held" the instant it can possibly
  // arrive, from either order.
  drawing.version += 1
  return { ...persisted, drawing, geometryOptions }
}

export const SAVE_FAILED = 'Could not save the drawing. Nothing was changed.'
export const CHANGED_ELSEWHERE = 'This drawing was changed elsewhere. It was reloaded.'

export interface DrawingsApi {
  drawings: PersistedDrawing[]
  isLoading: boolean
  isError: boolean
  // the last failure in words, or null; cleared by `dismissMessage` or the next successful write
  message: string | null
  dismissMessage(): void
  create(input: CreateInput): Promise<PersistedDrawing | null>
  // returns the server's saved copy (so a caller building an undo command has the real "after"
  // snapshot, version included), or null on failure
  update(drawingId: string, changes: DrawingChanges): Promise<PersistedDrawing | null>
  remove(drawingId: string): Promise<boolean>
  // M7.87: reactions to a `drawing.changed`/`system.resync` WS event (another tab or device changed
  // something) — the sync consumer in `useDrawingInteraction` is the only caller, never a direct user
  // action, so none of these report failure in words the way the ones above do.
  refetchAll(): void // the socket fell behind: refetch everything, patch nothing
  refetchOne(drawingId: string): Promise<void> // covers CREATE and UPDATE: insert or replace
  removeLocal(drawingId: string): void // a confirmed remote DELETE: drop it, no server call of our own
}

export function useDrawings(
  instrumentId: string,
  layoutId: string | null = null,
  chartSlotId: string | null = null,
): DrawingsApi {
  const queryClient = useQueryClient()
  const key = queryKeys.drawings(instrumentId, layoutId, chartSlotId)
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => listDrawings(instrumentId, layoutId, chartSlotId, signal),
    staleTime: 30_000,
  })
  const [message, setMessage] = useState<string | null>(null)

  const cached = useCallback(
    () => queryClient.getQueryData<PersistedDrawing[]>(key) ?? [],
    [queryClient, key],
  )
  const write = useCallback(
    (change: (list: PersistedDrawing[]) => PersistedDrawing[]) =>
      queryClient.setQueryData<PersistedDrawing[]>(key, (old) => change(old ?? [])),
    [queryClient, key],
  )
  const reload = useCallback(
    () => queryClient.invalidateQueries({ queryKey: key }),
    [queryClient, key],
  )

  const fail = useCallback(
    (error: unknown) => {
      setMessage(isDrawingConflict(error) ? CHANGED_ELSEWHERE : SAVE_FAILED)
      void reload() // the server's copy is the truth: a failed optimistic edit is rolled back to it
    },
    [reload],
  )

  const create = useCallback(
    async (input: CreateInput) => {
      try {
        const created = await createDrawing(input)
        if (belongsToView(created, instrumentId, layoutId, chartSlotId)) {
          write((list) => [...list, created])
        }
        setMessage(null)
        return created
      } catch (error) {
        fail(error)
        return null
      }
    },
    [write, fail, instrumentId, layoutId, chartSlotId],
  )

  const update = useCallback(
    async (drawingId: string, changes: DrawingChanges) => {
      const current = cached().find((entry) => entry.drawing.id === drawingId)
      if (current === undefined) return null
      write((list) =>
        list.map((entry) => (entry.drawing.id === drawingId ? withChanges(entry, changes) : entry)),
      )
      try {
        const saved = await updateDrawing(drawingId, current.drawing.version, changes)
        write((list) => list.map((entry) => (entry.drawing.id === drawingId ? saved : entry)))
        setMessage(null)
        return saved
      } catch (error) {
        fail(error)
        return null
      }
    },
    [cached, write, fail],
  )

  const remove = useCallback(
    async (drawingId: string) => {
      const current = cached().find((entry) => entry.drawing.id === drawingId)
      if (current === undefined) return false
      write((list) => list.filter((entry) => entry.drawing.id !== drawingId))
      try {
        await deleteDrawing(drawingId, current.drawing.version)
        setMessage(null)
        return true
      } catch (error) {
        fail(error)
        return false
      }
    },
    [cached, write, fail],
  )

  const refetchAll = useCallback(() => {
    void reload()
  }, [reload])

  const refetchOne = useCallback(
    async (drawingId: string) => {
      try {
        const fresh = await getDrawing(drawingId)
        if (fresh === null || !belongsToView(fresh, instrumentId, layoutId, chartSlotId)) {
          write((list) => list.filter((entry) => entry.drawing.id !== drawingId))
          return
        }
        write((list) =>
          list.some((entry) => entry.drawing.id === drawingId)
            ? list.map((entry) => (entry.drawing.id === drawingId ? fresh : entry))
            : [...list, fresh],
        )
      } catch {
        // best effort: a failed background refetch has no user action to report it against; the
        // drawing just stays at whatever it last was until the next event or page load corrects it
      }
    },
    [write, instrumentId, layoutId, chartSlotId],
  )

  const removeLocal = useCallback(
    (drawingId: string) => {
      write((list) => list.filter((entry) => entry.drawing.id !== drawingId))
    },
    [write],
  )

  return {
    drawings: query.data ?? [],
    isLoading: query.isPending,
    isError: query.isError,
    message,
    dismissMessage: useCallback(() => setMessage(null), []),
    create,
    update,
    remove,
    refetchAll,
    refetchOne,
    removeLocal,
  }
}
