import { describe, expect, it } from 'vitest'
import { delayForAttempt } from './websocket'

// M1.14's reconnect policy: attempt 1 ~0.5s, attempt 2 ~1s, attempt 3
// ~2s, attempt 4 ~4s, cap ~15s, jitter (0.5x-1x of the base delay).
describe('delayForAttempt', () => {
  it.each([
    [0, 500],
    [1, 1000],
    [2, 2000],
    [3, 4000],
  ])('attempt %i stays within jitter range of its %ims base delay', (attempt, base) => {
    const delay = delayForAttempt(attempt)
    expect(delay).toBeGreaterThanOrEqual(base * 0.5)
    expect(delay).toBeLessThanOrEqual(base)
  })

  it('keeps growing past the 4th named attempt, then caps at 15s', () => {
    // attempt 4 -> 8000ms base (2x attempt 3's 4000ms) — still below
    // the cap, so this must exceed the flat 4000ms attempt-3 delay.
    const attempt4 = delayForAttempt(4)
    expect(attempt4).toBeGreaterThan(4000)
    expect(attempt4).toBeLessThanOrEqual(8000)

    // Large attempts must actually hit the 15s cap, not just stay
    // bounded by the last named delay — this is exactly the gap found
    // and fixed while writing this test (the original implementation
    // flatlined at 4s forever and never reached the cap at all).
    for (const attempt of [5, 50, 1000]) {
      const delay = delayForAttempt(attempt)
      expect(delay).toBeLessThanOrEqual(15000)
      expect(delay).toBeGreaterThanOrEqual(7500) // 0.5x jitter floor of the 15000ms cap
    }
  })

  it('never returns a negative or zero delay', () => {
    for (let attempt = 0; attempt < 10; attempt++) {
      expect(delayForAttempt(attempt)).toBeGreaterThan(0)
    }
  })
})
