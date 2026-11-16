import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { CanonicalChartBar } from '../chart-engine/chart.types'
import { useChartKeyboard, type KeyboardPort } from './use-chart-keyboard'

function bar(index: number, over: Partial<CanonicalChartBar> = {}): CanonicalChartBar {
  const start = BigInt(1_700_000_000 + index * 60) * 1_000_000_000n
  return {
    startNs: start,
    endNs: start + 60_000_000_000n,
    open: '10.00',
    high: '12.00',
    low: '9.00',
    close: `${10 + index}.50`,
    volume: '100',
    revision: 1,
    settlementState: 'FINAL',
    buildId: null,
    ...over,
  }
}

function makePort(count = 50): KeyboardPort & {
  zoomed: string[]
  shown: number[]
  marked: (number | null)[]
} {
  const port = {
    zoomed: [] as string[],
    shown: [] as number[],
    marked: [] as (number | null)[],
    barCount: () => count,
    barAtIndex: (i: number) => (i >= 0 && i < count ? bar(i) : null),
    zoom: (direction: 'in' | 'out') => port.zoomed.push(direction),
    ensureVisible: (i: number) => port.shown.push(i),
    highlightBar: (i: number | null) => port.marked.push(i),
  }
  return port
}

function Harness({
  port,
  summary = 'AAPL, daily chart. Latest close 59.50.',
  withInput = false,
  indicators,
}: {
  port: KeyboardPort | null
  summary?: string
  withInput?: boolean
  indicators?: (chartSeconds: number) => string
}) {
  const keyboard = useChartKeyboard({
    port,
    zone: 'UTC',
    priceFormat: () => ({ precision: 2, minMove: 0.01 }),
    summary,
    ...(indicators === undefined ? {} : { indicators }),
  })
  return (
    <div>
      <div
        role="region"
        aria-label="chart"
        tabIndex={0}
        onKeyDown={keyboard.onKeyDown}
        onBlur={keyboard.onBlur}
      >
        {withInput && <input aria-label="inside" />}
      </div>
      <button>after</button>
      <div role="status" aria-live="polite" data-testid="live">
        {keyboard.announcement}
      </div>
    </div>
  )
}

const region = (): HTMLElement => screen.getByRole('region', { name: 'chart' })
const heard = (): string => screen.getByTestId('live').textContent ?? ''

async function focused(port: KeyboardPort | null = makePort()) {
  const view = render(<Harness port={port} />)
  region().focus()
  return view
}

describe('chart keyboard (M5.90, M5.91)', () => {
  it('Left from nothing reads the bar before the newest, and keeps moving', async () => {
    const port = makePort(50)
    await focused(port)
    await userEvent.keyboard('{ArrowLeft}')
    expect(heard()).toContain('close 58.50')
    expect(port.shown.at(-1)).toBe(48)
    expect(port.marked.at(-1)).toBe(48)
    await userEvent.keyboard('{ArrowLeft}')
    expect(heard()).toContain('close 57.50')
  })

  it('reads a bar as the canonical values: time in the chosen zone, OHLC, volume', async () => {
    await focused()
    await userEvent.keyboard('{ArrowRight}')
    expect(heard()).toBe(
      '14/11/2023, 23:02: open 10.00, high 12.00, low 9.00, close 59.50, volume 100',
    )
  })

  it('Page keys jump ten bars, Home and End go to the ends', async () => {
    const port = makePort(50)
    await focused(port)
    await userEvent.keyboard('{PageUp}')
    expect(port.shown.at(-1)).toBe(39)
    await userEvent.keyboard('{Home}')
    expect(port.shown.at(-1)).toBe(0)
    await userEvent.keyboard('{PageDown}')
    expect(port.shown.at(-1)).toBe(10)
    await userEvent.keyboard('{End}')
    expect(port.shown.at(-1)).toBe(49)
  })

  it('stays inside the loaded bars at either end', async () => {
    const port = makePort(3)
    await focused(port)
    await userEvent.keyboard('{Home}{ArrowLeft}{ArrowLeft}')
    expect(port.shown.slice(-2)).toEqual([0, 0])
    await userEvent.keyboard('{End}{ArrowRight}')
    expect(port.shown.at(-1)).toBe(2)
  })

  it('plus and minus zoom, and say so', async () => {
    const port = makePort()
    await focused(port)
    await userEvent.keyboard('+')
    expect(port.zoomed).toEqual(['in'])
    expect(heard()).toBe('Zoomed in')
    await userEvent.keyboard('-')
    expect(port.zoomed).toEqual(['in', 'out'])
    expect(heard()).toBe('Zoomed out')
  })

  it('Enter reads the summary until a bar has been moved to, then that bar', async () => {
    await focused()
    await userEvent.keyboard('{Enter}')
    expect(heard()).toBe('AAPL, daily chart. Latest close 59.50.')
    await userEvent.keyboard('{Home}{Enter}')
    expect(heard()).toContain('close 10.50')
    await userEvent.keyboard(' ')
    expect(heard()).toContain('close 10.50')
  })

  it('says the same thing twice when the same bar is read twice', async () => {
    await focused()
    await userEvent.keyboard('{Home}')
    const first = heard()
    await userEvent.keyboard('{Home}')
    expect(heard().trim()).toBe(first.trim())
    expect(heard()).not.toBe(first) // a different string, so the live region speaks again
  })

  it('falls back to the summary when the bar it moved to has just gone', async () => {
    const port = { ...makePort(5), barAtIndex: () => null }
    await focused(port)
    await userEvent.keyboard('{ArrowLeft}')
    expect(heard()).toBe('AAPL, daily chart. Latest close 59.50.')
  })

  it('says so when there are no bars', async () => {
    await focused(makePort(0))
    await userEvent.keyboard('{ArrowLeft}')
    expect(heard()).toBe('No bars are loaded.')
  })

  it('does nothing without a chart yet, but still keeps the arrow keys from scrolling the page', async () => {
    await focused(null)
    await userEvent.keyboard('{ArrowLeft}+{Enter}')
    expect(heard()).toBe('')
  })

  it('never takes Tab, so the region can always be left', async () => {
    const port = makePort()
    await focused(port)
    expect(fireEvent.keyDown(region(), { key: 'Tab' })).toBe(true) // true: not cancelled
    await userEvent.tab()
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'after' }))
  })

  it('leaves Ctrl, Alt and Meta combinations to the browser', async () => {
    const port = makePort()
    await focused(port)
    await userEvent.keyboard('{Control>}{ArrowLeft}{/Control}{Alt>}{Home}{/Alt}{Meta>}+{/Meta}')
    expect(port.shown).toEqual([])
    expect(port.zoomed).toEqual([])
  })

  it('arrow keys scroll nothing: the handled keys are cancelled, the others are not', async () => {
    await focused()
    expect(fireEvent.keyDown(region(), { key: 'ArrowLeft' })).toBe(false) // false: cancelled
    expect(fireEvent.keyDown(region(), { key: ' ' })).toBe(false)
    expect(fireEvent.keyDown(region(), { key: 'ArrowDown' })).toBe(true)
    expect(fireEvent.keyDown(region(), { key: 'a' })).toBe(true)
  })

  it('ignores keys typed into something inside the region', async () => {
    const port = makePort()
    render(<Harness port={port} withInput />)
    await userEvent.click(screen.getByLabelText('inside'))
    await userEvent.keyboard('{ArrowLeft}{Home}+')
    expect(port.shown).toEqual([])
    expect(port.zoomed).toEqual([])
  })

  it('takes the highlight away and forgets its place when focus leaves', async () => {
    const port = makePort(50)
    await focused(port)
    await userEvent.keyboard('{Home}')
    await userEvent.tab()
    expect(port.marked.at(-1)).toBeNull()
    region().focus()
    await userEvent.keyboard('{ArrowLeft}')
    expect(port.shown.at(-1)).toBe(48) // started again from the newest bar, not from bar 0
  })
})

describe('chart keyboard with indicators (M6.274)', () => {
  it('reads the indicator values of the bar it lands on after the bar itself', async () => {
    const asked: number[] = []
    render(
      <Harness
        port={makePort(50)}
        indicators={(seconds) => {
          asked.push(seconds)
          return `Indicators: EMA (20) at ${seconds}.`
        }}
      />,
    )
    region().focus()
    await userEvent.keyboard('{ArrowLeft}')
    // bar 48 starts at 1_700_000_000 + 48 * 60 seconds
    expect(asked.at(-1)).toBe(1_700_000_000 + 48 * 60)
    expect(heard()).toContain('close 58.50, volume 100. Indicators: EMA (20) at 1700002880.')
  })

  it('adds nothing when there are no indicator values for the bar', async () => {
    render(<Harness port={makePort(50)} indicators={() => ''} />)
    region().focus()
    await userEvent.keyboard('{ArrowLeft}')
    expect(heard().endsWith('volume 100')).toBe(true)
  })
})
