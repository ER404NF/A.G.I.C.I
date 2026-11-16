import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { IndicatorPlot } from '../chart-engine/chart-indicators'
import { IndicatorLegend } from './indicator-legend'

const PALETTE = ['#111111', '#222222', '#333333', '#444444', '#555555']

function plot(over: Partial<IndicatorPlot>): IndicatorPlot {
  return {
    key: 'k',
    instanceId: 'i',
    kind: 'line',
    paneIndex: 0,
    data: [{ time: 60, value: 1.5 }],
    colorSlot: 0,
    color: null,
    lineWidth: null,
    title: 't',
    label: 'IND',
    outputKey: 'value',
    fixedRange: null,
    referenceLevels: [],
    onPriceScale: true,
    ...over,
  }
}

const swatches = (root: HTMLElement) =>
  Array.from(root.querySelectorAll<HTMLElement>('[aria-hidden="true"]')).map(
    (el) => el.style.backgroundColor,
  )

describe('IndicatorLegend colours (M6.251)', () => {
  it('shows one swatch per line of a multi-line indicator, in the colours the chart draws', () => {
    const lines = ['upper', 'basis', 'lower'].map((outputKey, index) =>
      plot({ outputKey, label: 'BB (20, 2, SMA)', colorSlot: 1 + index }),
    )
    render(<IndicatorLegend plots={lines} palette={PALETTE} crosshair={null} reserveSpace />)
    const legend = screen.getByRole('group', { name: 'Indicator values' })
    // slots 1, 2, 3 of the palette, three DIFFERENT colours
    expect(swatches(legend)).toEqual(['rgb(34, 34, 34)', 'rgb(51, 51, 51)', 'rgb(68, 68, 68)'])
    expect(legend.textContent).toContain('BB (20, 2, SMA) upper 1.50 basis 1.50 lower 1.50')
  })

  it('a single-line indicator keeps one swatch before its label', () => {
    render(
      <IndicatorLegend
        plots={[plot({ colorSlot: 3, label: 'EMA (9)' })]}
        palette={PALETTE}
        crosshair={null}
        reserveSpace
      />,
    )
    const legend = screen.getByRole('group', { name: 'Indicator values' })
    expect(swatches(legend)).toEqual(['rgb(68, 68, 68)'])
    expect(legend.textContent).toContain('EMA (9) 1.50')
  })

  it('a histogram gets no swatch because it is coloured by sign, and a custom colour wins', () => {
    const plots = [
      plot({ outputKey: 'macd', label: 'MACD', colorSlot: 0, color: '#ff0000' }),
      plot({ outputKey: 'histogram', label: 'MACD', colorSlot: 1, kind: 'histogram' }),
    ]
    render(<IndicatorLegend plots={plots} palette={PALETTE} crosshair={null} reserveSpace />)
    const legend = screen.getByRole('group', { name: 'Indicator values' })
    expect(swatches(legend)).toEqual(['rgb(255, 0, 0)']) // only the line has one
    expect(within(legend).getByText(/histogram 1\.50/)).toBeTruthy()
  })
})
