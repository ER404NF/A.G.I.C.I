import { describe, expect, it } from 'vitest'
import type { IndicatorUpdate } from '../../../api/market-socket'
import type { IndicatorCalculation } from '../../../services/indicators.service'
import { applyIndicatorUpdate } from './indicator-live'
import { stableCalculationEnd } from './chart-indicators'

type Series = IndicatorCalculation['series'][number]

function point(time: number, value: number | null) {
  return {
    time_ns: String(time),
    values: { value },
    state: 'FINAL',
    gap_taint: false,
    contains_provisional_bar: false,
    contains_revised_bar: false,
    input_revision: 0,
  }
}

function series(instance: string, times: number[], over: Partial<Series> = {}): Series {
  return {
    instance_id: instance,
    indicator_id: 'ema',
    algorithm_version: '1',
    spec_hash: 'h',
    compatibility_profile: 'PLATFORM_V1',
    outputs: ['value'],
    points: times.map((t) => point(t, t / 10)),
    warmup: { first_valid_time_ns: null, bars_required: 1, bars_available: times.length },
    quality: {} as Series['quality'],
    error: null,
    ...over,
  }
}

function calculation(...all: Series[]): IndicatorCalculation {
  return { series: all } as unknown as IndicatorCalculation
}

function update(time: number, over: Partial<IndicatorUpdate> = {}): IndicatorUpdate {
  return {
    type: 'indicator_update',
    chart_id: 'c',
    instance_id: 'a',
    indicator_id: 'ema',
    time_ns: String(time),
    calculation_revision: 1,
    bar_revision: 0,
    values: { value: 99 },
    warmup: false,
    state: 'FINAL',
    ...over,
  }
}

describe('applyIndicatorUpdate', () => {
  it('appends the value of a newer bar to that instance only', () => {
    const before = calculation(series('a', [10, 20]), series('b', [10, 20]))
    const after = applyIndicatorUpdate(before, update(30))
    expect(after.series[0]!.points.map((p) => p.time_ns)).toEqual(['10', '20', '30'])
    expect(after.series[0]!.points[2]!.values).toEqual({ value: 99 })
    expect(after.series[1]).toBe(before.series[1]) // untouched, same object
    expect(before.series[0]!.points).toHaveLength(2) // the held calculation is never mutated
  })

  it('replaces the newest point when the same bar is revised, and says it was revised', () => {
    const after = applyIndicatorUpdate(
      calculation(series('a', [10, 20])),
      update(20, { bar_revision: 2, state: 'PROVISIONAL' }),
    )
    const points = after.series[0]!.points
    expect(points.map((p) => p.time_ns)).toEqual(['10', '20'])
    expect(points[1]).toMatchObject({
      values: { value: 99 },
      contains_provisional_bar: true,
      contains_revised_bar: true,
      input_revision: 2,
    })
  })

  it('never merges a point older than the newest one: that is for a fetch to settle', () => {
    const before = calculation(series('a', [10, 20, 30]))
    expect(applyIndicatorUpdate(before, update(20))).toBe(before)
  })

  it('compares times as integers, not as text', () => {
    const before = calculation(series('a', [9]))
    const after = applyIndicatorUpdate(before, update(10)) // "10" < "9" as text
    expect(after.series[0]!.points.map((p) => p.time_ns)).toEqual(['9', '10'])
  })

  it('starts an empty series and ignores an instance it does not hold or one that errored', () => {
    expect(
      applyIndicatorUpdate(calculation(series('a', [])), update(5)).series[0]!.points,
    ).toHaveLength(1)
    const other = calculation(series('z', [10]))
    expect(applyIndicatorUpdate(other, update(20))).toBe(other)
    const errored = calculation(series('a', [10], { error: 'INVALID_PARAMETERS' }))
    expect(applyIndicatorUpdate(errored, update(20))).toBe(errored)
    const wrongIndicator = calculation(series('a', [10]))
    expect(applyIndicatorUpdate(wrongIndicator, update(20, { indicator_id: 'rsi' }))).toBe(
      wrongIndicator,
    )
  })
})

describe('stableCalculationEnd', () => {
  const DAY = 86_400_000_000_000n
  it('rounds up to the next UTC midnight, so one day of live bars is one request', () => {
    const noon = 5n * DAY + DAY / 2n
    expect(stableCalculationEnd(noon.toString())).toBe((6n * DAY).toString())
    expect(stableCalculationEnd((noon + 60_000_000_000n).toString())).toBe((6n * DAY).toString())
  })
  it('keeps a midnight where it is, and moves on the moment the day turns', () => {
    expect(stableCalculationEnd((6n * DAY).toString())).toBe((6n * DAY).toString())
    expect(stableCalculationEnd((6n * DAY + 1n).toString())).toBe((7n * DAY).toString())
  })
})
