// M5.41-M5.43: FOLLOW_LIVE vs HISTORICAL_VIEW, and the generation guard for data requests.
import type { FollowState } from './chart.types'

// How many bars to the right of the viewport still count as "at the latest". Hysteresis keeps a
// small pan from flipping the mode back and forth.
export const FOLLOW_ENTER_BARS = 2
export const FOLLOW_EXIT_BARS = 8

// `barsAfter` = bars between the right edge of the viewport and the newest bar (0 = latest is
// visible at the edge). Once the user pans away the chart NEVER pulls them back on a new bar
// (M5.43); only scrolling back to the latest, or "Go to latest", re-enters FOLLOW_LIVE.
export function nextFollowState(previous: FollowState, barsAfter: number): FollowState {
  if (previous === 'FOLLOW_LIVE') {
    return barsAfter > FOLLOW_EXIT_BARS ? 'HISTORICAL_VIEW' : 'FOLLOW_LIVE'
  }
  return barsAfter <= FOLLOW_ENTER_BARS ? 'FOLLOW_LIVE' : 'HISTORICAL_VIEW'
}

// Should a new live bar move the viewport? Only while following (the library's own
// shiftVisibleRangeOnNewBar does the shift; this is the rule that decides whether to allow it).
export function shouldShiftOnNewBar(state: FollowState): boolean {
  return state === 'FOLLOW_LIVE'
}

// M5.37: late responses of a previous instrument/timeframe are ignored. `begin()` invalidates the
// previous request (aborting it) and returns a token that says whether it is still current.
export interface RequestToken {
  readonly signal: AbortSignal
  isCurrent(): boolean
}

export class RequestGuard {
  private instrumentGeneration = 0
  private timeframeGeneration = 0
  private controller: AbortController | null = null

  switchInstrument(): void {
    this.instrumentGeneration += 1
    this.controller?.abort()
    this.controller = null
  }

  switchTimeframe(): void {
    this.timeframeGeneration += 1
    this.controller?.abort()
    this.controller = null
  }

  // A new request of the SAME instrument/timeframe (e.g. a history page) does not cancel the
  // previous one: callers that need only-latest semantics call `switch*` first.
  begin(): RequestToken {
    const controller = new AbortController()
    this.controller = controller
    const instrument = this.instrumentGeneration
    const timeframe = this.timeframeGeneration
    return {
      signal: controller.signal,
      isCurrent: () =>
        instrument === this.instrumentGeneration &&
        timeframe === this.timeframeGeneration &&
        !controller.signal.aborted,
    }
  }
}
