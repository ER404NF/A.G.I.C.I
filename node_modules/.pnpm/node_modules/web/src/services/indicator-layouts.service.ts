// M6.191-M6.199: the user's indicator choices persist server-side (never only browser storage), so
// they follow the user across devices and reloads and the same set recalculates when the
// instrument changes. M6.199 keeps parameter edits and presentation edits on separate paths:
// `update` always sends `parameters` and always recalculates; `toggleVisible` never sends
// `parameters` and never recalculates — hiding an instance is presentation only.
import { useCallback, useEffect, useRef, useState } from 'react'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import type { components } from '../api/schema'

export type IndicatorLayout = components['schemas']['LayoutOut']
export type LayoutInstance = components['schemas']['InstanceOut']
type Scalar = string | number | boolean | null

const DEFAULT_LAYOUT_NAME = 'Default Analysis'

export function isVersionConflict(error: unknown): boolean {
  return error instanceof ApiRequestError && error.shape.code === 'CHART_LAYOUT_VERSION_CONFLICT'
}

async function listLayouts(): Promise<IndicatorLayout[]> {
  const { data, error } = await api.GET('/api/v1/chart-indicator-layouts')
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data.layouts
}

async function createDefaultLayout(): Promise<IndicatorLayout> {
  const { data, error } = await api.POST('/api/v1/chart-indicator-layouts', {
    body: { name: DEFAULT_LAYOUT_NAME, is_default: true },
  })
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data
}

async function addInstance(
  layoutId: string,
  expectedVersion: number,
  indicatorId: string,
  parameters: Record<string, Scalar>,
): Promise<IndicatorLayout> {
  const { data, error } = await api.POST('/api/v1/chart-indicator-layouts/{layout_id}/instances', {
    params: { path: { layout_id: layoutId } },
    body: {
      expected_version: expectedVersion,
      indicator_id: indicatorId,
      parameters,
      visible: true,
    },
  })
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data
}

async function updateInstance(
  layoutId: string,
  instanceId: string,
  expectedVersion: number,
  parameters: Record<string, Scalar>,
): Promise<IndicatorLayout> {
  const { data, error } = await api.PATCH(
    '/api/v1/chart-indicator-layouts/{layout_id}/instances/{instance_id}',
    {
      params: { path: { layout_id: layoutId, instance_id: instanceId } },
      body: { expected_version: expectedVersion, parameters },
    },
  )
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data
}

async function setVisibility(
  layoutId: string,
  instanceId: string,
  expectedVersion: number,
  visible: boolean,
): Promise<IndicatorLayout> {
  const { data, error } = await api.PATCH(
    '/api/v1/chart-indicator-layouts/{layout_id}/instances/{instance_id}',
    {
      params: { path: { layout_id: layoutId, instance_id: instanceId } },
      body: { expected_version: expectedVersion, visible },
    },
  )
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data
}

async function setStyle(
  layoutId: string,
  instanceId: string,
  expectedVersion: number,
  style: Record<string, unknown>,
): Promise<IndicatorLayout> {
  const { data, error } = await api.PATCH(
    '/api/v1/chart-indicator-layouts/{layout_id}/instances/{instance_id}',
    {
      params: { path: { layout_id: layoutId, instance_id: instanceId } },
      body: { expected_version: expectedVersion, style },
    },
  )
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data
}

async function reorderInstances(
  layoutId: string,
  expectedVersion: number,
  instanceIds: string[],
): Promise<IndicatorLayout> {
  const { data, error } = await api.POST('/api/v1/chart-indicator-layouts/{layout_id}/reorder', {
    params: { path: { layout_id: layoutId } },
    body: { expected_version: expectedVersion, instance_ids: instanceIds },
  })
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data
}

async function removeInstance(
  layoutId: string,
  instanceId: string,
  expectedVersion: number,
): Promise<IndicatorLayout> {
  const { data, error } = await api.DELETE(
    '/api/v1/chart-indicator-layouts/{layout_id}/instances/{instance_id}',
    {
      params: {
        path: { layout_id: layoutId, instance_id: instanceId },
        query: { expected_version: expectedVersion },
      },
    },
  )
  if (!data) throw new ApiRequestError(normalizeApiError(error))
  return data
}

export interface PersistedIndicator {
  instanceId: string
  indicatorId: string
  parameters: Record<string, Scalar>
  visible: boolean
  style: Record<string, unknown>
}

export function toPersisted(instance: LayoutInstance): PersistedIndicator {
  return {
    instanceId: instance.instance_id,
    indicatorId: instance.indicator_id,
    parameters: instance.parameters as Record<string, Scalar>,
    visible: instance.visible,
    style: instance.style,
  }
}

function fromLayout(layout: IndicatorLayout): Ready {
  return {
    kind: 'READY',
    layoutId: layout.layout_id,
    version: layout.version,
    instances: layout.instances.map(toPersisted),
  }
}

interface Ready {
  kind: 'READY'
  layoutId: string // '' = no layout exists yet; created lazily on the first add
  version: number
  instances: PersistedIndicator[]
}

export type LayoutState =
  | { kind: 'LOADING' }
  | { kind: 'UNAVAILABLE' } // could not be loaded; the chart still works, choices just are not saved
  | Ready

// The default layout, created empty on first use (M6.197: never pre-filled). Add/remove go straight
// to the server; a stale version is refetched and surfaced, never silently overwritten.
//
// Mutations are SERIALIZED through one queue (`queueRef`), not fired independently, so clicking two
// indicators in quick succession cannot race: two `add`s racing to create the first layout would
// otherwise both try to create the owner's one allowed default layout, and two adds racing on the
// same version would otherwise have the second one lose to a spurious "conflict" that was really
// just the first add's own follow-up, not another tab. `readyRef` — a plain ref, not React state —
// is what each queued step reads and writes, so a step always sees the PREVIOUS step's real result
// the instant it finishes, with no dependency on when React re-renders or effects flush.
export function useIndicatorLayout(): {
  state: LayoutState
  add: (indicatorId: string, parameters: Record<string, Scalar>) => void
  update: (instanceId: string, parameters: Record<string, Scalar>) => void
  toggleVisible: (instanceId: string, visible: boolean) => void
  // Replaces the whole style object (the server does too, never a deep merge), so callers pass the
  // full desired style, not just the one key they changed.
  updateStyle: (instanceId: string, style: Record<string, unknown>) => void
  reorder: (instanceIds: string[]) => void
  remove: (instanceId: string) => void
  conflictNote: string | null
} {
  const [state, setState] = useState<LayoutState>({ kind: 'LOADING' })
  const [conflictNote, setConflictNote] = useState<string | null>(null)
  const readyRef = useRef<{ layoutId: string; version: number } | null>(null)
  const queueRef = useRef<Promise<void>>(Promise.resolve())
  // React's Strict Mode double-invokes effects in development (mount, cleanup, mount): the setup
  // must reset this to `true`, not just the initial `useRef`, or that spurious first cleanup
  // leaves it `false` forever and every later `setState` below is silently skipped.
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const applyReady = useCallback((ready: Ready) => {
    readyRef.current = { layoutId: ready.layoutId, version: ready.version }
    if (mounted.current) setState(ready)
  }, [])

  useEffect(() => {
    let active = true
    void (async () => {
      try {
        const layouts = await listLayouts()
        const found = layouts.find((layout) => layout.is_default) ?? layouts[0] ?? null
        if (!active) return
        applyReady(
          found === null
            ? { kind: 'READY', layoutId: '', version: 0, instances: [] }
            : fromLayout(found),
        )
      } catch {
        if (active) setState({ kind: 'UNAVAILABLE' })
      }
    })()
    return () => {
      active = false
    }
  }, [applyReady])

  const reloadAfterConflict = useCallback(async () => {
    setConflictNote('The indicator list changed elsewhere. Reloaded.')
    try {
      const layouts = await listLayouts()
      const found = layouts.find((layout) => layout.is_default) ?? layouts[0]
      if (found) applyReady(fromLayout(found))
    } catch {
      // the retry itself failing leaves the previous state; the note already says why
    }
  }, [applyReady])

  // Chains `task` after whatever is already queued, unconditionally (a prior failure never blocks
  // a later, independent mutation).
  const enqueue = useCallback((task: () => Promise<void>) => {
    queueRef.current = queueRef.current.then(task, task)
  }, [])

  const add = useCallback(
    (indicatorId: string, parameters: Record<string, Scalar>) => {
      enqueue(async () => {
        const known = readyRef.current
        if (known === null) return // not READY yet (still loading, or unavailable)
        try {
          let layoutId = known.layoutId
          let version = known.version
          if (layoutId === '') {
            const created = await createDefaultLayout()
            layoutId = created.layout_id
            version = created.version
            readyRef.current = { layoutId, version }
          }
          applyReady(fromLayout(await addInstance(layoutId, version, indicatorId, parameters)))
        } catch (error) {
          if (isVersionConflict(error)) await reloadAfterConflict()
        }
      })
    },
    [enqueue, applyReady, reloadAfterConflict],
  )

  // M6.199: parameters change the MATH, so this always goes through the same recalculating PATCH
  // as any other write. Style (colour, width, visibility) must never be routed through here.
  const update = useCallback(
    (instanceId: string, parameters: Record<string, Scalar>) => {
      enqueue(async () => {
        const known = readyRef.current
        if (known === null || known.layoutId === '') return
        try {
          applyReady(
            fromLayout(await updateInstance(known.layoutId, instanceId, known.version, parameters)),
          )
        } catch (error) {
          if (isVersionConflict(error)) await reloadAfterConflict()
        }
      })
    },
    [enqueue, applyReady, reloadAfterConflict],
  )

  // Hiding/showing is presentation only (M6.199): it never sends `parameters`, so it never
  // recalculates. A hidden instance keeps its parameters and stays in the list — only what is
  // requested and drawn changes, decided by the caller from `visible`, not by this hook.
  const toggleVisible = useCallback(
    (instanceId: string, visible: boolean) => {
      enqueue(async () => {
        const known = readyRef.current
        if (known === null || known.layoutId === '') return
        try {
          applyReady(
            fromLayout(await setVisibility(known.layoutId, instanceId, known.version, visible)),
          )
        } catch (error) {
          if (isVersionConflict(error)) await reloadAfterConflict()
        }
      })
    },
    [enqueue, applyReady, reloadAfterConflict],
  )

  // M6.172: colour/width are presentation only (M6.199), same as visibility — never `parameters`,
  // never a recalculation. The server replaces the whole style object, so this does too.
  const updateStyle = useCallback(
    (instanceId: string, style: Record<string, unknown>) => {
      enqueue(async () => {
        const known = readyRef.current
        if (known === null || known.layoutId === '') return
        try {
          applyReady(fromLayout(await setStyle(known.layoutId, instanceId, known.version, style)))
        } catch (error) {
          if (isVersionConflict(error)) await reloadAfterConflict()
        }
      })
    },
    [enqueue, applyReady, reloadAfterConflict],
  )

  // M6.190: which pane a SEPARATE indicator lands in follows this order; presentation only, so it
  // never sends `parameters` either.
  const reorder = useCallback(
    (instanceIds: string[]) => {
      enqueue(async () => {
        const known = readyRef.current
        if (known === null || known.layoutId === '') return
        try {
          applyReady(fromLayout(await reorderInstances(known.layoutId, known.version, instanceIds)))
        } catch (error) {
          if (isVersionConflict(error)) await reloadAfterConflict()
        }
      })
    },
    [enqueue, applyReady, reloadAfterConflict],
  )

  const remove = useCallback(
    (instanceId: string) => {
      enqueue(async () => {
        const known = readyRef.current
        if (known === null || known.layoutId === '') return
        try {
          applyReady(fromLayout(await removeInstance(known.layoutId, instanceId, known.version)))
        } catch (error) {
          if (isVersionConflict(error)) await reloadAfterConflict()
        }
      })
    },
    [enqueue, applyReady, reloadAfterConflict],
  )

  return { state, add, update, toggleVisible, updateStyle, reorder, remove, conflictNote }
}
