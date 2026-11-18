import type {
  DerivedPoint,
  FundamentalsView,
  MetricPoint,
} from '../../services/fundamentals.service'
import { GROUP_ORDER, metricInfo, metricRank } from './metric-info'

// Turns what the server sent into a table: one column per period end, one row per metric. It only
// arranges; every cell holds the server's own point, untouched, so nothing shown can differ from
// what the provenance view reports.

export const MAX_COLUMNS = 4

export type Cell = { mode: 'value'; point: MetricPoint } | { mode: 'ttm'; point: DerivedPoint }

export interface OverviewRow {
  metric: string
  label: string
  cells: (Cell | null)[]
}

export interface OverviewGroup {
  title: string
  rows: OverviewRow[]
}

export interface OverviewModel {
  columns: string[] // ISO period-end (or as-of) dates, newest first
  groups: OverviewGroup[]
}

function referenceDate(point: MetricPoint): string | null {
  return point.period_end ?? point.instant_date
}

// A filed value beats one derived here when both exist for the same date.
function better(a: MetricPoint, b: MetricPoint): MetricPoint {
  if (a.origin !== b.origin) return a.origin === 'REPORTED' ? a : b
  return a
}

function valueModel(metrics: Record<string, MetricPoint[]>): OverviewModel {
  const all = Object.values(metrics).flat()
  // Columns are periods. Balance-sheet values are single dates, so they only decide the columns
  // when there is no duration at all; otherwise they are matched onto the duration columns.
  const durations = all.filter((p) => p.period_semantics !== 'INSTANT')
  const basis = durations.length > 0 ? durations : all
  const dates = [...new Set(basis.map(referenceDate).filter((d): d is string => d !== null))]
  const columns = dates.sort().reverse().slice(0, MAX_COLUMNS)

  const rows = new Map<string, OverviewRow>()
  for (const [metric, points] of Object.entries(metrics)) {
    const byDate = new Map<string, MetricPoint>()
    for (const point of points) {
      const date = referenceDate(point)
      if (date === null) continue
      const held = byDate.get(date)
      byDate.set(date, held ? better(held, point) : point)
    }
    const cells = columns.map((date) => {
      const point = byDate.get(date)
      return point ? ({ mode: 'value', point } as const) : null
    })
    if (cells.some((c) => c !== null)) {
      rows.set(metric, { metric, label: metricInfo(metric).label, cells })
    }
  }
  return group(rows, columns)
}

function ttmModel(metrics: Record<string, DerivedPoint[]>): OverviewModel {
  const dates = new Set<string>()
  for (const points of Object.values(metrics)) {
    for (const point of points) if (point.quarter_end) dates.add(point.quarter_end)
  }
  const columns = [...dates].sort().reverse().slice(0, MAX_COLUMNS)
  const rows = new Map<string, OverviewRow>()
  for (const [metric, points] of Object.entries(metrics)) {
    const byDate = new Map(points.map((p) => [p.quarter_end, p] as const))
    const cells = columns.map((date) => {
      const point = byDate.get(date)
      return point ? ({ mode: 'ttm', point } as const) : null
    })
    if (cells.some((c) => c !== null)) {
      rows.set(metric, { metric, label: metricInfo(metric).label, cells })
    }
  }
  return group(rows, columns)
}

function group(rows: Map<string, OverviewRow>, columns: string[]): OverviewModel {
  const groups = new Map<string, OverviewRow[]>()
  for (const row of rows.values()) {
    const title = metricInfo(row.metric).group
    groups.set(title, [...(groups.get(title) ?? []), row])
  }
  const ordered: OverviewGroup[] = []
  for (const title of GROUP_ORDER) {
    const members = groups.get(title)
    if (members) {
      ordered.push({
        title,
        rows: [...members].sort((a, b) => metricRank(a.metric) - metricRank(b.metric)),
      })
    }
  }
  return { columns, groups: ordered }
}

export function buildOverview(view: FundamentalsView): OverviewModel {
  return view.mode === 'ttm' ? ttmModel(view.metrics) : valueModel(view.metrics)
}

export function isEmpty(model: OverviewModel): boolean {
  return model.groups.length === 0
}
