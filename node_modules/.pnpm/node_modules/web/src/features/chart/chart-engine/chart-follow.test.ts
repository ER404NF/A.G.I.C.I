import { describe, expect, it } from 'vitest'
import {
  FOLLOW_ENTER_BARS,
  FOLLOW_EXIT_BARS,
  nextFollowState,
  RequestGuard,
  shouldShiftOnNewBar,
} from './chart-follow'

describe('nextFollowState', () => {
  it('stays in FOLLOW_LIVE for small pans and leaves it past the exit threshold', () => {
    expect(nextFollowState('FOLLOW_LIVE', FOLLOW_EXIT_BARS)).toBe('FOLLOW_LIVE')
    expect(nextFollowState('FOLLOW_LIVE', FOLLOW_EXIT_BARS + 1)).toBe('HISTORICAL_VIEW')
  })

  it('does not pull a user who panned away back to live on their own (M5.43)', () => {
    expect(nextFollowState('HISTORICAL_VIEW', FOLLOW_ENTER_BARS + 1)).toBe('HISTORICAL_VIEW')
    expect(nextFollowState('HISTORICAL_VIEW', 40)).toBe('HISTORICAL_VIEW')
  })

  it('re-enters FOLLOW_LIVE only when the latest bar is back at the edge', () => {
    expect(nextFollowState('HISTORICAL_VIEW', FOLLOW_ENTER_BARS)).toBe('FOLLOW_LIVE')
    expect(nextFollowState('HISTORICAL_VIEW', 0)).toBe('FOLLOW_LIVE')
  })

  it('a new bar may shift the viewport only while following', () => {
    expect(shouldShiftOnNewBar('FOLLOW_LIVE')).toBe(true)
    expect(shouldShiftOnNewBar('HISTORICAL_VIEW')).toBe(false)
  })
})

describe('RequestGuard (AAPL 1m -> NVDA 1m -> NVDA 15m, M5.37)', () => {
  it('marks the first request obsolete once the instrument is switched', () => {
    const guard = new RequestGuard()
    const aapl = guard.begin()
    expect(aapl.isCurrent()).toBe(true)
    guard.switchInstrument()
    expect(aapl.isCurrent()).toBe(false)
    expect(aapl.signal.aborted).toBe(true)
  })

  it('a timeframe switch obsoletes the previous timeframe request but not the new one', () => {
    const guard = new RequestGuard()
    guard.switchInstrument()
    const nvda1m = guard.begin()
    guard.switchTimeframe()
    const nvda15m = guard.begin()
    expect(nvda1m.isCurrent()).toBe(false)
    expect(nvda15m.isCurrent()).toBe(true)
  })

  it('a request of the same instrument and timeframe stays current (e.g. a history page)', () => {
    const guard = new RequestGuard()
    const first = guard.begin()
    const second = guard.begin()
    expect(first.isCurrent() && second.isCurrent()).toBe(true)
  })
})
