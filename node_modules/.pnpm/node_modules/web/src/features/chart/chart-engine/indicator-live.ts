// M6.130-M6.133: what a live indicator message does to the calculation the chart already holds.
// Pure. The server calculated the value (the same recurrence as the stored calculation); this only
// puts it in the right place. Anything that is not a clean append or a revision of the newest point
// is NOT guessed at: the caller fetches the calculation again.
import type { IndicatorCalculation } from '../../../services/indicators.service'
import type { IndicatorUpdate } from '../../../api/market-socket'

type Series = IndicatorCalculation['series'][number]
type Point = Series['points'][number]

function pointFrom(update: IndicatorUpdate): Point {
  return {
    time_ns: update.time_ns,
    values: update.values,
    state: update.state,
    gap_taint: false,
    contains_provisional_bar: update.state === 'PROVISIONAL',
    contains_revised_bar: update.bar_revision > 0,
    input_revision: update.bar_revision,
  }
}

// The calculation with the update applied, or the same object when nothing changes (so React Query
// and memoised layers do not redraw for nothing). A point older than the newest one held is never
// merged: that is the server's `indicator_invalidate`, handled by fetching again.
export function applyIndicatorUpdate(
  calculation: IndicatorCalculation,
  update: IndicatorUpdate,
): IndicatorCalculation {
  const index = calculation.series.findIndex(
    (s) => s.instance_id === update.instance_id && s.indicator_id === update.indicator_id,
  )
  const series = calculation.series[index]
  if (series === undefined || series.error) return calculation
  const last = series.points[series.points.length - 1]
  const incoming = BigInt(update.time_ns)
  let points: Point[]
  if (last === undefined || BigInt(last.time_ns) < incoming) {
    points = [...series.points, pointFrom(update)]
  } else if (BigInt(last.time_ns) === incoming) {
    points = [...series.points.slice(0, -1), pointFrom(update)]
  } else {
    return calculation
  }
  const next = [...calculation.series]
  next[index] = { ...series, points }
  return { ...calculation, series: next }
}
