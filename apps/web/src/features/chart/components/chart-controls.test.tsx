import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { allScaleAvailability } from '../chart-engine/chart-controls-model'
import { ChartControls, type ChartControlsProps } from './chart-controls'

function props(over: Partial<ChartControlsProps> = {}): ChartControlsProps {
  return {
    symbol: 'AAPL',
    instrumentType: 'EQUITY_COMMON',
    scaleMode: 'PRICE',
    scaleAvailability: allScaleAvailability(['10']),
    onScaleMode: vi.fn(),
    showVolume: true,
    onShowVolume: vi.fn(),
    sessionMode: 'REGULAR_ONLY',
    onSessionMode: vi.fn(),
    zoneMode: 'EXCHANGE',
    onZoneMode: vi.fn(),
    onReset: vi.fn(),
    ...over,
  }
}

describe('ChartControls', () => {
  it('reports each choice to its handler', async () => {
    const p = props()
    render(<ChartControls {...p} />)
    await userEvent.click(screen.getByRole('button', { name: '%' }))
    expect(p.onScaleMode).toHaveBeenCalledWith('PERCENT')
    await userEvent.click(screen.getByRole('button', { name: 'Volume' }))
    expect(p.onShowVolume).toHaveBeenCalledWith(false)
    await userEvent.click(screen.getByRole('button', { name: 'Extended hours' }))
    expect(p.onSessionMode).toHaveBeenCalledWith('EXTENDED')
    await userEvent.selectOptions(screen.getByLabelText('Time labels'), 'LOCAL')
    expect(p.onZoneMode).toHaveBeenCalledWith('LOCAL')
    await userEvent.click(screen.getByRole('button', { name: 'Reset view' }))
    expect(p.onReset).toHaveBeenCalledTimes(1)
  })

  it('shows which choice is on with aria-pressed, never with colour alone', () => {
    render(<ChartControls {...props({ scaleMode: 'LOG', showVolume: false })} />)
    expect(screen.getByRole('button', { name: 'Log' }).getAttribute('aria-pressed')).toBe('true')
    expect(screen.getByRole('button', { name: 'Price' }).getAttribute('aria-pressed')).toBe('false')
    expect(screen.getByRole('button', { name: 'Volume' }).getAttribute('aria-pressed')).toBe(
      'false',
    )
  })

  it('a disabled mode says why, to a pointer and to assistive technology', async () => {
    const p = props({ scaleAvailability: allScaleAvailability(['0']) })
    render(<ChartControls {...p} />)
    const log = screen.getByRole('button', { name: 'Log' }) as HTMLButtonElement
    expect(log.disabled).toBe(true)
    expect(log.title).toMatch(/above zero/)
    expect(log.getAttribute('aria-description')).toBe(log.title)
    await userEvent.click(log)
    expect(p.onScaleMode).not.toHaveBeenCalled()
    const price = screen.getByRole('button', { name: 'Price' }) as HTMLButtonElement
    expect(price.title).toBe('')
  })

  it('names the group by the symbol', () => {
    render(<ChartControls {...props({ symbol: 'NVDA' })} />)
    expect(screen.getByRole('group', { name: 'Price scale for NVDA' })).toBeTruthy()
  })

  it('offers the session as a choice only where there is one', () => {
    const view = render(<ChartControls {...props()} />)
    const group = screen.getByRole('group', { name: 'Session' })
    expect(within(group).getAllByRole('button')).toHaveLength(2)
    view.unmount()
    render(
      <ChartControls
        {...props({ instrumentType: 'CRYPTO_SPOT_PAIR', sessionMode: 'CONTINUOUS' })}
      />,
    )
    expect(screen.queryByRole('group', { name: 'Session' })).toBeNull()
    expect(screen.getByText(/Session: 24\/7/)).toBeTruthy()
    expect(screen.getByText(/fixed for this market/)).toBeTruthy()
  })

  it('a reference series shows a fixed daily session', () => {
    render(
      <ChartControls
        {...props({ instrumentType: 'FX_REFERENCE_PAIR', sessionMode: 'REFERENCE_DAILY' })}
      />,
    )
    expect(screen.getByText(/Session: Daily observations/)).toBeTruthy()
  })

  it('lists the three label zones', () => {
    render(<ChartControls {...props({ zoneMode: 'UTC' })} />)
    const select = screen.getByLabelText('Time labels') as HTMLSelectElement
    expect(select.value).toBe('UTC')
    expect(
      within(select)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Exchange time', 'My time', 'UTC'])
  })
})

describe('ChartControls save image (05-03)', () => {
  it('offers Save image only when the page can do it, and reports the click', async () => {
    const view = render(<ChartControls {...props()} />)
    expect(screen.queryByRole('button', { name: 'Save image' })).toBeNull()
    view.unmount()
    const onSaveImage = vi.fn()
    render(<ChartControls {...props({ onSaveImage })} />)
    await userEvent.click(screen.getByRole('button', { name: 'Save image' }))
    expect(onSaveImage).toHaveBeenCalledTimes(1)
  })
})
