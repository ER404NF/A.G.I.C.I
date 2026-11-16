import { describe, expect, it } from 'vitest'
import { createTimeAxis } from './drawing-time-axis'

const DAY = 86_400_000_000_000n
// Friday, Monday, Tuesday: the weekend takes no horizontal space, so Monday is one bar after Friday
const FRI = 1_700_000_000_000_000_000n
const MON = FRI + 3n * DAY
const TUE = MON + DAY

describe('createTimeAxis (M7.3, M7.10)', () => {
  it('has no axis without bars or with a bad step', () => {
    expect(createTimeAxis([], DAY)).toBeNull()
    expect(createTimeAxis([FRI], 0n)).toBeNull()
  })

  it('maps bar times to whole positions', () => {
    const axis = createTimeAxis([FRI, MON, TUE], DAY)!
    expect(axis.logicalOf(FRI)).toBe(0)
    expect(axis.logicalOf(MON)).toBe(1)
    expect(axis.logicalOf(TUE)).toBe(2)
  })

  it('interpolates inside a gap: Sunday sits between Friday and Monday', () => {
    const axis = createTimeAxis([FRI, MON, TUE], DAY)!
    const sunday = FRI + 2n * DAY
    expect(axis.logicalOf(sunday)).toBeCloseTo(2 / 3, 9)
  })

  it('extrapolates with the bar step before the first and after the last bar', () => {
    const axis = createTimeAxis([FRI, MON, TUE], DAY)!
    expect(axis.logicalOf(TUE + 3n * DAY)).toBe(5)
    expect(axis.logicalOf(FRI - 2n * DAY)).toBe(-2)
  })

  it('round-trips time -> position -> time exactly on bar times and near-exactly between', () => {
    const axis = createTimeAxis([FRI, MON, TUE], DAY)!
    for (const time of [FRI, MON, TUE, TUE + 5n * DAY, FRI - 4n * DAY]) {
      expect(axis.timeOf(axis.logicalOf(time))).toBe(time)
    }
    const sunday = FRI + 2n * DAY
    const back = axis.timeOf(axis.logicalOf(sunday))
    const error = back > sunday ? back - sunday : sunday - back
    expect(error <= 1_000_000n).toBe(true) // well under a millisecond
  })

  it('handles distances beyond 2^53 nanoseconds without losing the bar step', () => {
    const axis = createTimeAxis([FRI, MON], DAY)!
    const far = MON + 400n * DAY // ~3.5e16 ns from the last bar
    expect(axis.logicalOf(far)).toBeCloseTo(401, 6)
    expect(axis.timeOf(401)).toBe(far)
  })

  it('a single bar still maps around itself', () => {
    const axis = createTimeAxis([FRI], DAY)!
    expect(axis.logicalOf(FRI + 2n * DAY)).toBe(2)
    expect(axis.timeOf(-1)).toBe(FRI - DAY)
  })
})
