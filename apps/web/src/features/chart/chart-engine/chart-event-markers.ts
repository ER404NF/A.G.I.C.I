// M9.25: where an event goes on the chart. Pure: no chart library, no canvas.
//
// An event is marked at the moment this system FIRST KNEW of it (its availability time), never at the
// time it says it happened, so a chart cannot show a headline on a bar that closed before anyone here
// could have read it. The marker sits on the bar that was open at that moment; if the moment falls
// in a gap between bars (a weekend, a halt) it sits on the next bar, the first one a decision could
// have used it on. An event before the first loaded bar or after the last one has no bar to sit on
// and gets no marker (it is still in the list under the chart).
//
// Several events in one bar are ONE marker with a count (M9.25), so a busy day stays readable.
import { epochNsToChartSeconds } from './chart-time'
import type { CanonicalChartBar } from './chart.types'

export interface MarkerEvent {
  id: string
  // the instant the system first knew of the event, as the API sends it
  availableAt: string
}

export interface EventMarker {
  barStartNs: bigint
  // the bar's start as the chart's coordinate (UTC seconds)
  timeSeconds: number
  count: number
  eventIds: string[]
}

const NS_PER_MS = 1_000_000n

export function instantToNs(iso: string): bigint | null {
  const ms = Date.parse(iso)
  return Number.isNaN(ms) ? null : BigInt(ms) * NS_PER_MS
}

// the first bar that is still open at (or starts after) `ns`: bars are sorted by start
function firstBarEndingAfter(bars: readonly CanonicalChartBar[], ns: bigint): number {
  let low = 0
  let high = bars.length
  while (low < high) {
    const middle = (low + high) >> 1
    if ((bars[middle] as CanonicalChartBar).endNs > ns) high = middle
    else low = middle + 1
  }
  return low
}

export function placeEventMarkers(
  bars: readonly CanonicalChartBar[],
  events: readonly MarkerEvent[],
): EventMarker[] {
  const first = bars[0]
  if (first === undefined || events.length === 0) return []
  const placed = new Map<number, string[]>()
  // events in the order they became known, so a stack lists them oldest first
  const ordered = events
    .map((event) => ({ event, ns: instantToNs(event.availableAt) }))
    .filter((entry): entry is { event: MarkerEvent; ns: bigint } => entry.ns !== null)
    .sort((a, b) => (a.ns < b.ns ? -1 : a.ns > b.ns ? 1 : a.event.id.localeCompare(b.event.id)))
  for (const { event, ns } of ordered) {
    if (ns < first.startNs) continue // before the data on the chart
    const at = firstBarEndingAfter(bars, ns)
    if (at >= bars.length) continue // after the newest bar: nowhere to put it yet
    const ids = placed.get(at)
    if (ids === undefined) placed.set(at, [event.id])
    else ids.push(event.id)
  }
  return [...placed.entries()]
    .sort(([a], [b]) => a - b)
    .map(([index, eventIds]) => {
      const bar = bars[index] as CanonicalChartBar
      return {
        barStartNs: bar.startNs,
        timeSeconds: epochNsToChartSeconds(bar.startNs),
        count: eventIds.length,
        eventIds,
      }
    })
}
