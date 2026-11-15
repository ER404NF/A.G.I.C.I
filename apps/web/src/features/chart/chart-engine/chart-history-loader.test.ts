import { describe, expect, it } from 'vitest'
import { bar } from '../test/chart.fixtures'
import {
  HistoryLoader,
  MAX_PREFETCH_BARS,
  MIN_PREFETCH_BARS,
  prefetchThreshold,
  RETRY_COOLDOWN_MS,
} from './chart-history-loader'

function loader(now: () => number = () => 0) {
  return new HistoryLoader({ timeframeSeconds: 60, batchBars: 1000, now })
}

describe('prefetchThreshold', () => {
  it('is half the visible bars, bounded to 100-500 (M5.188)', () => {
    expect(prefetchThreshold(50)).toBe(MIN_PREFETCH_BARS)
    expect(prefetchThreshold(300)).toBe(150)
    expect(prefetchThreshold(5000)).toBe(MAX_PREFETCH_BARS)
  })
})

describe('HistoryLoader', () => {
  it('requests only when the bars before the viewport fall under the threshold', () => {
    const history = loader()
    expect(history.shouldRequest(500, 120)).toBe(false)
    expect(history.shouldRequest(99, 120)).toBe(true)
  })

  it('asks for a window that ends at the earliest canonical bar (M5.46, M5.166)', () => {
    const ticket = loader().begin(bar(2000).startNs)
    expect(ticket?.window.endNs).toBe(bar(2000).startNs)
    expect(ticket?.window.startNs).toBe(bar(1000).startNs) // 1000 one-minute bars earlier
  })

  it('never starts a second request while one is pending (request storm, M5.189)', () => {
    const history = loader()
    expect(history.begin(bar(2000).startNs)).not.toBeNull()
    expect(history.state).toBe('PREFETCHING')
    expect(history.shouldRequest(0, 120)).toBe(false)
    expect(history.begin(bar(2000).startNs)).toBeNull()
  })

  it('an empty window is not exhaustion: only the coverage start is', () => {
    const history = loader()
    const ticket = history.begin(bar(2000).startNs)!
    history.complete(ticket, { barsReturned: 0, reachedCoverageStart: false })
    expect(history.state).toBe('IDLE') // e.g. a weekend gap: keep going
    const next = history.begin(bar(1000).startNs)!
    history.complete(next, { barsReturned: 40, reachedCoverageStart: true })
    expect(history.state).toBe('EXHAUSTED')
    expect(history.shouldRequest(0, 120)).toBe(false) // stops asking at the left edge
  })

  it('reopening lets an exhausted series ask again (cache invalidation, M5.51)', () => {
    const history = loader()
    history.complete(history.begin(bar(500).startNs)!, {
      barsReturned: 1,
      reachedCoverageStart: true,
    })
    history.reopen()
    expect(history.shouldRequest(0, 120)).toBe(true)
  })

  it('backs off after a failure and retries only after the cooldown', () => {
    let clock = 0
    const history = loader(() => clock)
    history.fail(history.begin(bar(500).startNs)!)
    expect(history.state).toBe('RETRYABLE_ERROR')
    expect(history.shouldRequest(0, 120)).toBe(false)
    expect(history.begin(bar(500).startNs)).toBeNull()
    clock = RETRY_COOLDOWN_MS
    expect(history.shouldRequest(0, 120)).toBe(true)
    expect(history.begin(bar(500).startNs)).not.toBeNull()
  })

  it('ignores a response from a previous instrument or timeframe (generation guard)', () => {
    const history = loader()
    const stale = history.begin(bar(500).startNs)!
    history.reset() // the user switched instrument/timeframe
    expect(history.state).toBe('IDLE')
    expect(history.complete(stale, { barsReturned: 10, reachedCoverageStart: true })).toBe(false)
    expect(history.fail(stale)).toBe(false)
    expect(history.state).toBe('IDLE') // the stale response changed nothing
  })

  it('a source that cannot serve older data blocks further automatic requests', () => {
    const history = loader()
    history.blockBySource(history.begin(bar(500).startNs)!)
    expect(history.state).toBe('BLOCKED_BY_SOURCE')
    expect(history.shouldRequest(0, 120)).toBe(false)
  })
})
