import { describe, expect, it, vi } from 'vitest'
import { bar, bars } from '../test/chart.fixtures'
import type { CanonicalChartBar } from './chart.types'
import {
  ChartSession,
  type BarsPage,
  type BarsRequest,
  type ChartControllerPort,
  type ChartIdentity,
  type RangeReport,
  type VisibleRange,
} from './chart-session'
import { RETRY_COOLDOWN_MS } from './chart-history-loader'

const AAPL: ChartIdentity = { instrumentId: 'AAPL', timeframe: '1m', session: 'REGULAR_ONLY' }
const NVDA_1M: ChartIdentity = { instrumentId: 'NVDA', timeframe: '1m', session: 'REGULAR_ONLY' }
const NVDA_15M: ChartIdentity = { instrumentId: 'NVDA', timeframe: '15m', session: 'REGULAR_ONLY' }

interface Deferred<T> {
  promise: Promise<T>
  resolve: (value: T) => void
  reject: (reason: Error) => void
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void
  let reject!: (reason: Error) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

class FakePort implements ChartControllerPort {
  readonly calls: string[] = []
  readonly setData_ = vi.fn<(bars: readonly CanonicalChartBar[]) => void>()
  readonly update_ = vi.fn<(bar: CanonicalChartBar, historical: boolean) => void>()
  readonly restore_ = vi.fn<(range: VisibleRange) => void>()
  scrolled = 0

  setData(data: readonly CanonicalChartBar[]): void {
    this.calls.push('setData')
    this.setData_(data)
  }
  update(b: CanonicalChartBar, historical: boolean): void {
    this.calls.push('update')
    this.update_(b, historical)
  }
  restoreViewport(range: VisibleRange): void {
    this.calls.push('restore')
    this.restore_(range)
  }
  scrollToRealtime(): void {
    this.calls.push('scroll')
    this.scrolled += 1
  }
}

// A fetch whose responses the test controls, keyed by request order.
function controlledFetch() {
  const requests: BarsRequest[] = []
  const pending: Deferred<BarsPage>[] = []
  const fetchBars = (request: BarsRequest): Promise<BarsPage> => {
    requests.push(request)
    const d = deferred<BarsPage>()
    pending.push(d)
    return d.promise
  }
  return { fetchBars, requests, pending }
}

const tick = (): Promise<void> => new Promise((resolve) => setTimeout(resolve, 0))

function range(fromMinute: number, toMinute: number): VisibleRange {
  return { fromNs: bar(fromMinute).startNs, toNs: bar(toMinute).startNs }
}

function report(overrides: Partial<RangeReport> = {}): RangeReport {
  return { barsBefore: 500, barsAfter: 0, visibleBars: 100, range: range(100, 150), ...overrides }
}

async function loaded(count = 200, from = 1000) {
  const port = new FakePort()
  const remote = controlledFetch()
  const session = new ChartSession(port, remote.fetchBars)
  const loading = session.load(AAPL)
  remote.pending[0]!.resolve({ bars: bars(count, from), reachedCoverageStart: false })
  await loading
  return { port, remote, session }
}

describe('initial load', () => {
  it('replaces the series data once and becomes READY_LIVE', async () => {
    const { port, session } = await loaded(50)
    expect(port.setData_).toHaveBeenCalledTimes(1)
    expect(session.snapshot()).toMatchObject({
      lifecycle: 'READY_LIVE',
      dataRequest: 'IDLE',
      barCount: 50,
      error: null,
    })
  })

  it('reports a failed load as an error, not as an empty chart', async () => {
    const port = new FakePort()
    const remote = controlledFetch()
    const session = new ChartSession(port, remote.fetchBars)
    const loading = session.load(AAPL)
    remote.pending[0]!.reject(new Error('source unavailable'))
    await loading
    expect(session.snapshot()).toMatchObject({
      lifecycle: 'ERROR',
      dataRequest: 'ERROR',
      error: 'source unavailable',
    })
    expect(port.setData_).not.toHaveBeenCalled()
  })
})

describe('races (M5.192, M5.193)', () => {
  it('a late 1m response never overwrites the 15m the user chose last', async () => {
    const port = new FakePort()
    const remote = controlledFetch()
    const session = new ChartSession(port, remote.fetchBars)
    const one = session.load({ ...AAPL, timeframe: '1m' })
    const fifteen = session.load({ ...AAPL, timeframe: '15m' })

    remote.pending[1]!.resolve({ bars: bars(30, 500), reachedCoverageStart: false }) // 15m: fast
    await fifteen
    remote.pending[0]!.resolve({ bars: bars(99, 0), reachedCoverageStart: false }) // 1m: late
    await one

    expect(port.setData_).toHaveBeenCalledTimes(1)
    expect(port.setData_.mock.calls[0]?.[0]).toHaveLength(30)
    expect(session.snapshot()).toMatchObject({ barCount: 30 })
    expect(session.snapshot().identity?.timeframe).toBe('15m')
    expect(remote.requests[0]?.signal.aborted).toBe(true) // the 1m request was cancelled
  })

  it('AAPL -> NVDA: data, identity and live events all agree on NVDA', async () => {
    const port = new FakePort()
    const remote = controlledFetch()
    const session = new ChartSession(port, remote.fetchBars)
    const aapl = session.load(AAPL)
    const nvda = session.load(NVDA_1M)
    remote.pending[1]!.resolve({ bars: bars(10, 0), reachedCoverageStart: false })
    await nvda
    remote.pending[0]!.resolve({ bars: bars(77, 0), reachedCoverageStart: false }) // AAPL arrives late
    await aapl

    expect(port.setData_).toHaveBeenCalledTimes(1)
    expect(session.snapshot().barCount).toBe(10)
    expect(session.snapshot().identity?.instrumentId).toBe('NVDA')
    // a live AAPL bar (the old subscription) must not touch the NVDA chart
    expect(session.onLive('AAPL', bar(10))).toBe('ignored')
    expect(port.update_).not.toHaveBeenCalled()
    expect(session.onLive('NVDA', bar(10))).toBe('applied')
  })

  it('an aborted request that fails is not reported as an error', async () => {
    const port = new FakePort()
    const remote = controlledFetch()
    const session = new ChartSession(port, remote.fetchBars)
    const first = session.load(AAPL)
    const second = session.load(NVDA_15M)
    remote.pending[0]!.reject(new Error('aborted'))
    remote.pending[1]!.resolve({ bars: bars(5, 0), reachedCoverageStart: false })
    await Promise.all([first, second])
    expect(session.snapshot()).toMatchObject({ error: null, lifecycle: 'READY_LIVE' })
  })
})

describe('history and scroll anchoring (M5.190)', () => {
  it('prepends 1000 older bars once and restores the same visible range', async () => {
    const { port, remote, session } = await loaded(200, 1000)
    const visible = range(1100, 1150)
    const pendingRequest = session.onVisibleRange(report({ barsBefore: 99, range: visible }))
    await tick()

    const request = remote.requests[1]!
    expect(request.window?.endNs).toBe(bar(1000).startNs) // ends at the earliest canonical bar
    remote.pending[1]!.resolve({ bars: bars(1000, 0), reachedCoverageStart: false })
    await pendingRequest

    expect(port.setData_).toHaveBeenCalledTimes(2) // initial + ONE controlled prepend
    expect(port.setData_.mock.calls[1]?.[0]).toHaveLength(1200)
    expect(port.restore_).toHaveBeenCalledTimes(1)
    expect(port.restore_).toHaveBeenCalledWith(visible) // same candles under the same place
    // the restore comes after the data replacement
    expect(port.calls.slice(-2)).toEqual(['setData', 'restore'])
  })

  it('does not start a second request while one is pending (request storm)', async () => {
    const { remote, session } = await loaded()
    const first = session.onVisibleRange(report({ barsBefore: 10 }))
    await tick()
    void session.onVisibleRange(report({ barsBefore: 5 }))
    void session.onVisibleRange(report({ barsBefore: 1 }))
    await tick()
    expect(remote.requests).toHaveLength(2) // initial + exactly one history request
    remote.pending[1]!.resolve({ bars: bars(10, 900), reachedCoverageStart: false })
    await first
  })

  it('ignores an older page that arrives after an instrument switch', async () => {
    const { port, remote, session } = await loaded()
    const older = session.onVisibleRange(report({ barsBefore: 10 }))
    await tick()
    const switching = session.load(NVDA_1M)
    remote.pending[2]!.resolve({ bars: bars(7, 0), reachedCoverageStart: false })
    await switching
    remote.pending[1]!.resolve({ bars: bars(500, 0), reachedCoverageStart: false }) // AAPL history
    await older
    expect(session.snapshot().barCount).toBe(7)
    expect(port.setData_).toHaveBeenCalledTimes(2) // AAPL initial, NVDA initial; never the page
  })

  it('stops asking once coverage says the beginning was reached', async () => {
    const { remote, session } = await loaded()
    const done = session.onVisibleRange(report({ barsBefore: 10 }))
    await tick()
    remote.pending[1]!.resolve({ bars: bars(10, 900), reachedCoverageStart: true })
    await done
    expect(session.snapshot().history).toBe('EXHAUSTED')
    await session.onVisibleRange(report({ barsBefore: 0 }))
    expect(remote.requests).toHaveLength(2)
  })

  it('an initial page that already reaches the coverage start is exhausted from the start', async () => {
    const port = new FakePort()
    const remote = controlledFetch()
    const session = new ChartSession(port, remote.fetchBars)
    const loading = session.load(AAPL)
    remote.pending[0]!.resolve({ bars: bars(20, 0), reachedCoverageStart: true })
    await loading
    await session.onVisibleRange(report({ barsBefore: 0 }))
    expect(remote.requests).toHaveLength(1)
  })

  it('retries a failed history request only after the cooldown', async () => {
    let clock = 0
    const port = new FakePort()
    const remote = controlledFetch()
    const session = new ChartSession(port, remote.fetchBars, () => clock)
    const loading = session.load(AAPL)
    remote.pending[0]!.resolve({ bars: bars(200, 1000), reachedCoverageStart: false })
    await loading
    const failing = session.onVisibleRange(report({ barsBefore: 10 }))
    await tick()
    remote.pending[1]!.reject(new Error('network'))
    await failing
    expect(session.snapshot().history).toBe('RETRYABLE_ERROR')

    await session.onVisibleRange(report({ barsBefore: 10 }))
    expect(remote.requests).toHaveLength(2) // still cooling down
    clock = RETRY_COOLDOWN_MS
    void session.onVisibleRange(report({ barsBefore: 10 }))
    await tick()
    expect(remote.requests).toHaveLength(3)
    remote.pending[2]!.resolve({ bars: bars(10, 900), reachedCoverageStart: false })
  })
})

describe('live updates and follow mode (M5.191, M5.43)', () => {
  it('appends a new bar and updates the last one', async () => {
    const { port, session } = await loaded(10, 0)
    expect(session.onLive('AAPL', bar(10))).toBe('applied') // append
    expect(session.onLive('AAPL', bar(10, { revision: 2, close: '11.5' }))).toBe('applied')
    expect(port.update_.mock.calls.map(([, historical]) => historical)).toEqual([false, false])
    expect(session.snapshot().barCount).toBe(11)
  })

  it('tells its listeners when a new bar is added, not for each revision of the newest', async () => {
    const { session } = await loaded(10, 0)
    let told = 0
    session.onChange(() => (told += 1))
    session.onLive('AAPL', bar(10))
    expect(told).toBe(1)
    expect(session.snapshot().barCount).toBe(11)
    session.onLive('AAPL', bar(10, { revision: 2, close: '11.5' }))
    session.onLive('AAPL', bar(10, { revision: 3, close: '11.6' }))
    expect(told).toBe(1)
  })

  it('never pulls a user who panned away back to now; Go to latest returns to the edge', async () => {
    const { port, session } = await loaded(300, 0)
    await session.onVisibleRange(report({ barsBefore: 500, barsAfter: 0 }))
    expect(session.snapshot().follow).toBe('FOLLOW_LIVE')

    await session.onVisibleRange(report({ barsBefore: 500, barsAfter: 100 })) // panned 100 bars left
    expect(session.snapshot()).toMatchObject({
      follow: 'HISTORICAL_VIEW',
      lifecycle: 'READY_HISTORICAL',
    })

    session.onLive('AAPL', bar(300)) // a new bar arrives
    expect(port.scrolled).toBe(0) // the session never moves the viewport by itself

    session.goToLatest()
    expect(port.scrolled).toBe(1)
    expect(session.snapshot()).toMatchObject({ follow: 'FOLLOW_LIVE', lifecycle: 'READY_LIVE' })
  })

  it('applies revisions 1, 3, 2 in that order and ends on 3 (M5.194)', async () => {
    const { port, session } = await loaded(5, 0)
    const revision = (n: number) => bar(4, { revision: n, close: String(10 + n) })
    expect(session.onLive('AAPL', revision(1))).toBe('ignored') // already applied (loaded as 1)
    expect(session.onLive('AAPL', revision(3))).toBe('applied')
    expect(session.onLive('AAPL', revision(2))).toBe('ignored')
    expect(port.update_).toHaveBeenCalledTimes(1)
    expect(port.update_.mock.calls[0]?.[0].close).toBe('13')
  })

  it('an older known bar goes through the historical update path', async () => {
    const { port, session } = await loaded(10, 0)
    expect(session.onLive('AAPL', bar(3, { revision: 2 }))).toBe('applied')
    expect(port.update_).toHaveBeenCalledWith(expect.objectContaining({ revision: 2 }), true)
  })

  it('asks for a reload instead of guessing when an older bar is unknown', async () => {
    const port = new FakePort()
    const remote = controlledFetch()
    const session = new ChartSession(port, remote.fetchBars)
    const loading = session.load(AAPL)
    remote.pending[0]!.resolve({ bars: [bar(0), bar(2), bar(4)], reachedCoverageStart: false })
    await loading
    expect(session.onLive('AAPL', bar(1))).toBe('reconcile')
    expect(session.snapshot().needsReload).toBe(true)
    expect(port.update_).not.toHaveBeenCalled()
  })

  it('a backend lineage change marks the chart for reload and applies nothing', async () => {
    const port = new FakePort()
    const remote = controlledFetch()
    const session = new ChartSession(port, remote.fetchBars)
    const loading = session.load(AAPL)
    remote.pending[0]!.resolve({
      bars: [bar(0, { buildId: 'build-a' }), bar(1, { buildId: 'build-a' })],
      reachedCoverageStart: false,
    })
    await loading
    expect(session.onLive('AAPL', bar(2, { buildId: 'build-b' }))).toBe('stale')
    expect(session.snapshot()).toMatchObject({ needsReload: true, barCount: 2 })
    expect(port.update_).not.toHaveBeenCalled()
  })

  it('rejects a bar it cannot draw faithfully and changes nothing (M5.154)', async () => {
    const { port, session } = await loaded(5, 0)
    const outcome = session.onLive('AAPL', bar(5, { high: '99999999999999999999' }))
    expect(outcome).toBe('rejected')
    expect(session.snapshot().barCount).toBe(5) // not stored
    expect(port.update_).not.toHaveBeenCalled() // no candle without its volume, or vice versa
    expect(session.snapshot().error).toMatch(/chart range/)
  })
})

describe('catch-up after the socket reconnects (M5.159, ACC 83)', () => {
  it('folds the canonical latest bars in without replacing or erasing what is held', async () => {
    const { port, remote, session } = await loaded(10, 0)
    port.setData_.mockClear()
    const done = session.catchUp()
    expect(remote.requests[1]).toMatchObject({ identity: AAPL, window: null })
    remote.pending[1]!.resolve({
      // bars 0..8 are older than the newest held bar (9); 9 is revised; 10 and 11 are new
      bars: [...bars(9, 0), bar(9, { revision: 2, close: '12.00' }), bar(10), bar(11)],
      reachedCoverageStart: false,
    })
    await done
    expect(port.setData_).not.toHaveBeenCalled() // history is never erased or reloaded
    expect(port.update_.mock.calls.map(([b]) => [b.close, b.revision])).toEqual([
      ['12.00', 2],
      ['11.00', 1],
      ['11.00', 1],
    ])
    expect(session.snapshot().barCount).toBe(12)
  })

  it('leaves bars from before the held window alone instead of asking for a reload', async () => {
    const { port, remote, session } = await loaded(10, 5)
    const done = session.catchUp()
    remote.pending[1]!.resolve({ bars: [bar(0), bar(1), bar(15)], reachedCoverageStart: false })
    await done
    expect(port.update_).toHaveBeenCalledTimes(1)
    expect(session.snapshot().needsReload).toBe(false)
  })

  it('ignores a revision it already holds', async () => {
    const { port, remote, session } = await loaded(10, 0)
    const done = session.catchUp()
    remote.pending[1]!.resolve({ bars: [bar(9)], reachedCoverageStart: false })
    await done
    expect(port.update_).not.toHaveBeenCalled()
  })

  it('a failed catch-up changes nothing and reports no error on the chart', async () => {
    const { port, remote, session } = await loaded(10, 0)
    const done = session.catchUp()
    remote.pending[1]!.reject(new Error('network down'))
    await done
    expect(port.update_).not.toHaveBeenCalled()
    expect(session.snapshot()).toMatchObject({ error: null, barCount: 10 })
  })

  it('does nothing before anything is loaded', async () => {
    const remote = controlledFetch()
    const session = new ChartSession(new FakePort(), remote.fetchBars)
    await session.catchUp()
    expect(remote.requests).toHaveLength(0)
  })

  it('an answer that arrives after a switch of instrument is dropped', async () => {
    const { port, remote, session } = await loaded(10, 0)
    const done = session.catchUp()
    const switching = session.load(NVDA_1M)
    remote.pending[2]!.resolve({ bars: bars(5, 0), reachedCoverageStart: false })
    await switching
    remote.pending[1]!.resolve({ bars: [bar(10), bar(11)], reachedCoverageStart: false })
    await done
    expect(remote.requests[1]!.signal.aborted).toBe(true)
    expect(port.update_).not.toHaveBeenCalled()
    expect(session.snapshot().barCount).toBe(5)
  })

  it('a destroyed chart drops the answer', async () => {
    const { port, remote, session } = await loaded(10, 0)
    const done = session.catchUp()
    session.destroy()
    remote.pending[1]!.resolve({ bars: [bar(10)], reachedCoverageStart: false })
    await done
    expect(port.update_).not.toHaveBeenCalled()
  })

  it('a newer catch-up replaces an older one that has not answered', async () => {
    const { port, remote, session } = await loaded(10, 0)
    const first = session.catchUp()
    const second = session.catchUp()
    expect(remote.requests[1]!.signal.aborted).toBe(true)
    remote.pending[2]!.resolve({ bars: [bar(10)], reachedCoverageStart: false })
    remote.pending[1]!.resolve({ bars: [bar(10), bar(11)], reachedCoverageStart: false })
    await Promise.all([first, second])
    expect(port.update_).toHaveBeenCalledTimes(1)
    expect(session.snapshot().barCount).toBe(11)
  })
})

describe('lifecycle', () => {
  it('destroy aborts what is in flight and ignores late answers', async () => {
    const port = new FakePort()
    const remote = controlledFetch()
    const session = new ChartSession(port, remote.fetchBars)
    const loading = session.load(AAPL)
    session.destroy()
    expect(remote.requests[0]?.signal.aborted).toBe(true)
    remote.pending[0]!.resolve({ bars: bars(5, 0), reachedCoverageStart: false })
    await loading
    expect(session.snapshot().lifecycle).toBe('DESTROYED')
  })

  it('notifies listeners on state changes', async () => {
    const port = new FakePort()
    const remote = controlledFetch()
    const session = new ChartSession(port, remote.fetchBars)
    const seen: string[] = []
    session.onChange(() => seen.push(session.snapshot().lifecycle))
    const loading = session.load(AAPL)
    remote.pending[0]!.resolve({ bars: bars(5, 0), reachedCoverageStart: false })
    await loading
    expect(seen).toContain('LOADING_INITIAL')
    expect(seen.at(-1)).toBe('READY_LIVE')
  })
})
