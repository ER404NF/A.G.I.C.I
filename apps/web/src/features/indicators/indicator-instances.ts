// M6.157, M6.170-M6.171, M6.177-M6.178, M6.189-M6.190: the chart's indicator instances and how they
// map to panes. Pure logic: instances are keyed by their UUID, never by indicator name, so
// EMA 20 / EMA 50 / EMA 200 can coexist.
import type { components } from '../../api/schema'

type Layout = components['schemas']['LayoutOut']
export type IndicatorInstance = Layout['instances'][number]

// M5 reserved pane 0 = PRICE and pane 1 = VOLUME; indicator panes start at 2 and are allocated
// dynamically, never "RSI is always pane 2".
export const FIRST_INDICATOR_PANE = 2
export const MAX_VISIBLE_SEPARATE_PANES = 8 // M6.189 default guard

export type PaneAssignment =
  | { kind: 'PRICE' } // an overlay on the price pane, on the price scale
  | { kind: 'PANE'; paneIndex: number }
  | { kind: 'HIDDEN' } // hidden instances keep their persisted settings but draw nothing
  | { kind: 'OVER_LIMIT' } // beyond the visible-pane guard: not drawn, and the UI says why

export interface PolicyOf {
  (indicatorId: string): 'PRICE_OVERLAY' | 'SEPARATE'
}

// Panes follow pane_order; hiding one releases its pane and the next one moves up (no empty pane).
export function allocatePanes(
  instances: readonly IndicatorInstance[],
  policyOf: PolicyOf,
  hasVolumePane = true,
): Map<string, PaneAssignment> {
  const assignments = new Map<string, PaneAssignment>()
  const ordered = [...instances].sort((a, b) => a.pane_order - b.pane_order)
  let next = hasVolumePane ? FIRST_INDICATOR_PANE : FIRST_INDICATOR_PANE - 1
  let separate = 0
  for (const instance of ordered) {
    if (!instance.visible) {
      assignments.set(instance.instance_id, { kind: 'HIDDEN' })
    } else if (policyOf(instance.indicator_id) === 'PRICE_OVERLAY') {
      assignments.set(instance.instance_id, { kind: 'PRICE' })
    } else if (separate >= MAX_VISIBLE_SEPARATE_PANES) {
      assignments.set(instance.instance_id, { kind: 'OVER_LIMIT' })
    } else {
      assignments.set(instance.instance_id, { kind: 'PANE', paneIndex: next })
      next += 1
      separate += 1
    }
  }
  return assignments
}

// M6.190: reorder by moving one instance; returns the full id list the backend `reorder` needs
// (every instance exactly once).
export function moveInstance(
  instances: readonly IndicatorInstance[],
  instanceId: string,
  toIndex: number,
): string[] {
  const ids = [...instances].sort((a, b) => a.pane_order - b.pane_order).map((i) => i.instance_id)
  const from = ids.indexOf(instanceId)
  if (from === -1) throw new RangeError('unknown instance')
  const target = Math.min(Math.max(toIndex, 0), ids.length - 1)
  ids.splice(from, 1)
  ids.splice(target, 0, instanceId)
  return ids
}

// M6.177-M6.178: what a remove or a hide leaves behind.
export function afterRemove(
  instances: readonly IndicatorInstance[],
  instanceId: string,
): IndicatorInstance[] {
  return instances.filter((i) => i.instance_id !== instanceId)
}

// Live calculation is only needed for what is drawn (hidden instances may be suspended).
export function needsLiveCalculation(instance: IndicatorInstance): boolean {
  return instance.visible
}

// The instance a layout conflict (409) should be reconciled against: keep the server's list and
// re-apply nothing silently; the caller shows "the layout changed elsewhere" (M6.195).
export function isVersionConflict(error: unknown): boolean {
  return (
    typeof error === 'object' &&
    error !== null &&
    'shape' in error &&
    (error as { shape?: { code?: string } }).shape?.code === 'CHART_LAYOUT_VERSION_CONFLICT'
  )
}
