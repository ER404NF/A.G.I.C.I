import { afterEach, describe, expect, it } from 'vitest'
import { CHART_PERF_FLAG, CHART_PERF_PREFIX, timed } from './chart-perf'

const flags = globalThis as Record<string, unknown>

afterEach(() => {
  delete flags[CHART_PERF_FLAG]
  performance.clearMeasures()
})

const measures = (name: string): PerformanceEntry[] =>
  performance.getEntriesByName(`${CHART_PERF_PREFIX}${name}`)

describe('timed (05-B12, M5.184)', () => {
  it('returns what the work returns, and records nothing unless a benchmark asks for it', () => {
    expect(timed('x', () => 42)).toBe(42)
    expect(measures('x')).toHaveLength(0)
  })

  it('records one measure per call when switched on, and still returns the value', () => {
    flags[CHART_PERF_FLAG] = true
    expect(timed('x', () => 'done')).toBe('done')
    timed('x', () => undefined)
    expect(measures('x')).toHaveLength(2)
    expect(measures('x')[0]!.duration).toBeGreaterThanOrEqual(0)
  })

  it('only the value true switches it on', () => {
    flags[CHART_PERF_FLAG] = 'yes'
    timed('x', () => 1)
    flags[CHART_PERF_FLAG] = 1
    timed('x', () => 1)
    expect(measures('x')).toHaveLength(0)
  })

  it('records the time of work that throws, and lets the error through', () => {
    flags[CHART_PERF_FLAG] = true
    expect(() =>
      timed('x', () => {
        throw new Error('boom')
      }),
    ).toThrow('boom')
    expect(measures('x')).toHaveLength(1)
  })

  it('names the entries by chart so they cannot be mistaken for anything else', () => {
    flags[CHART_PERF_FLAG] = true
    timed('setData', () => undefined)
    expect(performance.getEntriesByType('measure').map((e) => e.name)).toContain('tp-chart:setData')
  })
})
