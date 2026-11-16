import { act, render, screen } from '@testing-library/react'
import { Profiler, useState, type JSX } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { CanonicalChartBar } from '../chart-engine/chart.types'
import { OhlcvLegend, type LegendPort } from './ohlcv-legend'

function bar(
  second: number,
  close: string,
  over: Partial<CanonicalChartBar> = {},
): CanonicalChartBar {
  return {
    startNs: BigInt(second) * 1_000_000_000n,
    endNs: BigInt(second + 60) * 1_000_000_000n,
    open: '10.00',
    high: '12.50',
    low: '9.75',
    close,
    volume: '2500',
    revision: 1,
    settlementState: 'FINAL',
    buildId: null,
    ...over,
  }
}

const BARS = [bar(1_700_000_000, '10.25'), bar(1_700_000_060, '11.40')]

// The port the controller offers, with a way to drive the crosshair by hand.
function makePort(bars: CanonicalChartBar[] = BARS) {
  const listeners = new Set<(time: number | null) => void>()
  const dataListeners = new Set<() => void>()
  const port: LegendPort & { subscribed: number; released: number; dataReleased: number } = {
    subscribed: 0,
    released: 0,
    dataReleased: 0,
    subscribeData: (listener) => {
      dataListeners.add(listener)
      return () => {
        dataListeners.delete(listener)
        port.dataReleased += 1
      }
    },
    subscribeCrosshair: (listener) => {
      listeners.add(listener)
      port.subscribed += 1
      return () => {
        listeners.delete(listener)
        port.released += 1
      }
    },
    barAt: (time) => bars.find((b) => Number(b.startNs / 1_000_000_000n) === time) ?? null,
    latestBar: () => bars[bars.length - 1] ?? null,
  }
  return {
    port,
    emit: (time: number | null) => listeners.forEach((l) => l(time)),
    changed: () => dataListeners.forEach((l) => l()),
    listeners,
    dataListeners,
  }
}

// requestAnimationFrame by hand: nothing runs until a frame is flushed.
let frames: Map<number, FrameRequestCallback>
let nextFrame: number
const flushFrame = (): void => {
  const due = [...frames.entries()]
  frames.clear()
  act(() => due.forEach(([, callback]) => callback(0)))
}

beforeEach(() => {
  frames = new Map()
  nextFrame = 1
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
    const id = nextFrame++
    frames.set(id, callback)
    return id
  })
  vi.stubGlobal('cancelAnimationFrame', (id: number) => frames.delete(id))
})
afterEach(() => vi.unstubAllGlobals())

const legend = (): HTMLElement => screen.getByRole('group', { name: 'Price values' })
const props = { zone: 'UTC', timeframeSeconds: 60 }

describe('OhlcvLegend (05-B4)', () => {
  it('shows the newest bar, exactly, while the pointer is off the chart', () => {
    const { port } = makePort()
    render(<OhlcvLegend port={port} {...props} />)
    expect(legend().textContent).toContain('Latest 14/11/2023, 22:14')
    expect(legend().textContent).toContain('O 10.00')
    expect(legend().textContent).toContain('H 12.50')
    expect(legend().textContent).toContain('L 9.75')
    expect(legend().textContent).toContain('C 11.40')
    expect(legend().textContent).toContain('Vol 2.5K')
    expect(legend().textContent).toContain('Body +1.40')
  })

  it('follows the crosshair to the bar under it and returns to the newest on leaving', () => {
    const { port, emit } = makePort()
    render(<OhlcvLegend port={port} {...props} />)
    emit(1_700_000_000)
    flushFrame()
    expect(legend().textContent).toContain('Bar 14/11/2023, 22:13')
    expect(legend().textContent).toContain('C 10.25')
    emit(null)
    flushFrame()
    expect(legend().textContent).toContain('Latest')
    expect(legend().textContent).toContain('C 11.40')
  })

  it('a crosshair over a time with no bar shows dashes, not the neighbouring bar and not zeros', () => {
    const { port, emit } = makePort()
    render(<OhlcvLegend port={port} {...props} />)
    emit(1_800_000_000)
    flushFrame()
    expect(legend().textContent).toContain('O —')
    expect(legend().textContent).toContain('C —')
    expect(legend().textContent).not.toMatch(/\b0(\.0+)?\b/)
  })

  it('a port that throws is no value, not a crash', () => {
    const { port, emit } = makePort()
    port.barAt = () => {
      throw new Error('chart is gone')
    }
    render(<OhlcvLegend port={port} {...props} />)
    emit(1_700_000_000)
    flushFrame()
    expect(legend().textContent).toContain('O —')
  })

  it('no chart yet: dashes', () => {
    render(<OhlcvLegend port={null} {...props} />)
    expect(legend().textContent).toContain('C —')
  })

  it('reads the newest bar again when the chart says its data changed (a live bar)', () => {
    const bars = [...BARS]
    const { port, changed } = makePort(bars)
    render(<OhlcvLegend port={port} {...props} />)
    expect(legend().textContent).toContain('C 11.40')
    bars[1] = bar(1_700_000_060, '11.95')
    expect(legend().textContent).toContain('C 11.40') // nothing was told yet
    changed()
    flushFrame()
    expect(legend().textContent).toContain('C 11.95')
    bars.push(bar(1_700_000_120, '12.10')) // a new minute appends
    changed()
    flushFrame()
    expect(legend().textContent).toContain('C 12.10')
  })

  it('a burst of live bars costs one read per frame', () => {
    const { port, changed } = makePort()
    render(<OhlcvLegend port={port} {...props} />)
    for (let i = 0; i < 50; i += 1) changed()
    expect(frames.size).toBe(1)
  })

  it('stops listening for data when the chart is replaced or the legend goes', () => {
    const first = makePort()
    const second = makePort()
    const view = render(<OhlcvLegend port={first.port} {...props} />)
    first.changed()
    expect(frames.size).toBe(1)
    view.rerender(<OhlcvLegend port={second.port} {...props} />)
    expect(first.port.dataReleased).toBe(1)
    expect(first.dataListeners.size).toBe(0)
    expect(frames.size).toBe(0) // the pending read of the old chart was cancelled
    view.unmount()
    expect(second.dataListeners.size).toBe(0)
  })

  it('labels a daily bar by its date in the zone it was given', () => {
    const { port } = makePort()
    render(<OhlcvLegend port={port} {...props} timeframeSeconds={86_400} zone="Asia/Tokyo" />)
    expect(legend().textContent).toContain('Latest 15/11/2023')
    expect(legend().textContent).not.toMatch(/\d\d:\d\d/) // a daily bar has no time of day
  })

  it('forgets the hovered bar when it is handed another chart', () => {
    const first = makePort()
    const second = makePort([bar(1_700_000_000, '77.77')])
    const view = render(<OhlcvLegend port={first.port} {...props} />)
    first.emit(1_700_000_000)
    flushFrame()
    expect(legend().textContent).toContain('Bar ')
    view.rerender(<OhlcvLegend port={second.port} {...props} />)
    expect(legend().textContent).toContain('Latest')
    expect(legend().textContent).toContain('C 77.77')
  })

  it('shows the exact volume on hover and is not a live region', () => {
    const { port } = makePort()
    render(<OhlcvLegend port={port} {...props} />)
    expect(screen.getByText('2.5K').parentElement?.getAttribute('title')).toBe('2500')
    expect(legend().closest('[aria-live]')).toBeNull()
    expect(legend().getAttribute('aria-live')).toBeNull()
  })

  it('listens once and lets go on unmount, with nothing left to fire', () => {
    const { port, emit, listeners } = makePort()
    const view = render(<OhlcvLegend port={port} {...props} />)
    view.rerender(<OhlcvLegend port={port} {...props} timeframeSeconds={300} />)
    expect(port.subscribed).toBe(1)
    emit(1_700_000_000)
    expect(frames.size).toBe(1)
    view.unmount()
    expect(port.released).toBe(1)
    expect(listeners.size).toBe(0)
    expect(frames.size).toBe(0) // the pending frame was cancelled
  })

  it('a burst of crosshair moves costs one render per frame, and the page around it none', () => {
    const { port, emit } = makePort()
    let pageRenders = 0
    let legendRenders = 0
    function Page(): JSX.Element {
      pageRenders += 1
      useState(0)
      return (
        <Profiler id="legend" onRender={() => (legendRenders += 1)}>
          <OhlcvLegend port={port} {...props} />
        </Profiler>
      )
    }
    render(<Page />)
    const pageBefore = pageRenders
    const legendBefore = legendRenders
    for (let i = 0; i < 200; i += 1) emit(i % 2 === 0 ? 1_700_000_000 : 1_700_000_060)
    expect(legendRenders).toBe(legendBefore) // nothing rendered yet: all coalesced into one frame
    expect(frames.size).toBe(1)
    flushFrame()
    expect(legendRenders - legendBefore).toBe(1)
    expect(pageRenders).toBe(pageBefore) // the crosshair state lives in the legend
    expect(legend().textContent).toContain('C 11.40') // the last move of the burst wins
  })
})
