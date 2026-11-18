import { describe, expect, it } from 'vitest'
import type { CanonicalChartBar } from './chart.types'
import { instantToNs, placeEventMarkers } from './chart-event-markers'

const DAY = 86_400n * 1_000_000_000n
const START = 1_780_000_000n * 1_000_000_000n // a fixed instant, in nanoseconds

function bar(startNs: bigint, lengthNs: bigint = DAY): CanonicalChartBar {
  return {
    startNs,
    endNs: startNs + lengthNs,
    open: '1',
    high: '2',
    low: '1',
    close: '2',
    volume: '1',
    revision: 1,
    settlementState: 'FINAL',
    buildId: null,
  }
}

function iso(ns: bigint): string {
  return new Date(Number(ns / 1_000_000n)).toISOString()
}

// three consecutive daily bars: day 0, day 1, day 2
const BARS = [bar(START), bar(START + DAY), bar(START + 2n * DAY)]

describe('where an event goes on the chart', () => {
  it('puts an event on the bar that was open when the system first knew of it', () => {
    const markers = placeEventMarkers(BARS, [
      { id: 'a', availableAt: iso(START + DAY + 3_600n * 1_000_000_000n) },
    ])
    expect(markers).toHaveLength(1)
    expect(markers[0]?.barStartNs).toBe(START + DAY)
    expect(markers[0]?.timeSeconds).toBe(Number((START + DAY) / 1_000_000_000n))
    expect(markers[0]?.eventIds).toEqual(['a'])
  })

  it('treats a bar as open from its start up to, not including, its end', () => {
    const atStart = placeEventMarkers(BARS, [{ id: 'a', availableAt: iso(START + DAY) }])
    const atEnd = placeEventMarkers(BARS, [{ id: 'b', availableAt: iso(START + DAY + DAY) }])
    expect(atStart[0]?.barStartNs).toBe(START + DAY)
    expect(atEnd[0]?.barStartNs).toBe(START + 2n * DAY) // the end belongs to the next bar
  })

  it('puts an event that became known in a gap on the next bar, never on the one before', () => {
    const withGap = [bar(START), bar(START + 3n * DAY)] // two days with no bars
    const markers = placeEventMarkers(withGap, [{ id: 'g', availableAt: iso(START + 2n * DAY) }])
    expect(markers[0]?.barStartNs).toBe(START + 3n * DAY)
  })

  it('gives an event no marker before the first bar or after the last one', () => {
    expect(
      placeEventMarkers(BARS, [{ id: 'early', availableAt: iso(START - 1_000_000_000n) }]),
    ).toEqual([])
    expect(placeEventMarkers(BARS, [{ id: 'late', availableAt: iso(START + 3n * DAY) }])).toEqual(
      [],
    )
  })

  it('stacks several events in one bar into one marker with a count, oldest first', () => {
    const markers = placeEventMarkers(BARS, [
      { id: 'third', availableAt: iso(START + 3n * 3_600n * 1_000_000_000n) },
      { id: 'first', availableAt: iso(START + 1n * 3_600n * 1_000_000_000n) },
      { id: 'second', availableAt: iso(START + 2n * 3_600n * 1_000_000_000n) },
      { id: 'next day', availableAt: iso(START + DAY + 1_000_000_000n) },
    ])
    expect(markers.map((m) => [m.count, m.eventIds])).toEqual([
      [3, ['first', 'second', 'third']],
      [1, ['next day']],
    ])
  })

  it('marks events known at the same instant in a stable order', () => {
    const at = iso(START + 1_000_000_000n)
    const markers = placeEventMarkers(BARS, [
      { id: 'b', availableAt: at },
      { id: 'a', availableAt: at },
    ])
    expect(markers[0]?.eventIds).toEqual(['a', 'b'])
  })

  it('skips an event whose time cannot be read and handles no bars or no events', () => {
    expect(placeEventMarkers(BARS, [{ id: 'x', availableAt: 'not a time' }])).toEqual([])
    expect(placeEventMarkers([], [{ id: 'x', availableAt: iso(START) }])).toEqual([])
    expect(placeEventMarkers(BARS, [])).toEqual([])
    expect(instantToNs('2026-06-10T13:30:30Z')).toBe(1_781_098_230_000_000_000n)
    expect(instantToNs('2026-06-10T13:30:30.123456+00:00')).toBe(1_781_098_230_123_000_000n)
  })

  it('uses the availability time, so a marker never sits before anyone could have known', () => {
    // the event "happened" on day 0 but was first known on day 2: the marker is on day 2
    const markers = placeEventMarkers(BARS, [
      { id: 'late news', availableAt: iso(START + 2n * DAY + 1n) },
    ])
    expect(markers[0]?.barStartNs).toBe(START + 2n * DAY)
  })
})
