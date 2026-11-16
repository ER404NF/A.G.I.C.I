import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { ChartStatusBar, type ChartStatusBarProps } from './chart-status-bar'

function props(over: Partial<ChartStatusBarProps> = {}): ChartStatusBarProps {
  return { source: null, freshness: null, lifecycle: null, banner: null, onRetry: vi.fn(), ...over }
}

describe('ChartStatusBar (05-B5)', () => {
  it('says nothing when there is nothing to say, but keeps its row open so the chart does not move', () => {
    const view = render(<ChartStatusBar {...props()} />)
    expect(view.container.textContent).toBe('')
    const spacer = view.container.firstElementChild!
    expect(spacer.getAttribute('aria-hidden')).toBe('true')
    expect(spacer.className).toContain('min-h-6')
  })

  it('shows the source, freshness and lifecycle as words, with the detail on hover', () => {
    render(
      <ChartStatusBar
        {...props({
          source: {
            headline: 'IEX via Alpaca',
            details: 'Free IEX feed; not consolidated U.S. SIP coverage.',
          },
          freshness: { text: 'LIVE · IEX', reason: 'recent event on a healthy connection' },
          lifecycle: { text: 'Not active · delisted' },
        })}
      />,
    )
    const list = screen.getByRole('list', { name: 'Data source' })
    const items = within(list).getAllByRole('listitem')
    expect(items.map((i) => i.textContent)).toEqual([
      'IEX via Alpaca',
      'LIVE · IEX',
      'Not active · delisted',
    ])
    expect(items[0]!.title).toMatch(/not consolidated/)
    expect(items[1]!.title).toBe('recent event on a healthy connection')
    expect(items[2]!.title).toBe('')
  })

  it('a banner sits beside the chart as a status with its message', () => {
    render(
      <ChartStatusBar
        {...props({
          banner: {
            code: 'KNOWN_GAPS',
            message: 'Data gap: 2 missing intervals',
            action: null,
            blocking: false,
          },
        })}
      />,
    )
    expect(screen.getByRole('status').textContent).toBe('Data gap: 2 missing intervals')
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('how a chart works is a badge with the sentence on hover; a problem is a sentence', () => {
    const view = render(
      <ChartStatusBar
        {...props({
          liveNotice: { text: 'Live updates arrive on the 1m chart.', badge: 'Stored data' },
        })}
      />,
    )
    const badge = screen.getByRole('listitem')
    expect(badge.textContent).toBe('Stored data')
    expect(badge.title).toBe('Live updates arrive on the 1m chart.')
    expect(screen.queryByRole('status')).toBeNull()
    view.unmount()
    render(<ChartStatusBar {...props({ liveNotice: { text: 'Live feed reconnecting.' } })} />)
    expect(screen.getByRole('status').textContent).toBe('Live feed reconnecting.')
    expect(screen.queryByRole('listitem')).toBeNull()
  })

  it('retry calls back', async () => {
    const p = props({
      banner: {
        code: 'SOURCE_UNAVAILABLE',
        message: 'not responding',
        action: 'RETRY',
        blocking: true,
      },
    })
    render(<ChartStatusBar {...p} />)
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(p.onRetry).toHaveBeenCalledTimes(1)
  })

  it('the data sources action is a link, inside a router and outside one', () => {
    const banner = {
      code: 'NO_MARKET_DATA_SOURCE' as const,
      message: 'No chart data source is configured for this instrument.',
      action: 'VIEW_DATA_SOURCES' as const,
      blocking: true,
    }
    const standalone = render(<ChartStatusBar {...props({ banner })} />)
    expect(screen.getByRole('link', { name: 'View data sources' }).getAttribute('href')).toBe(
      '/app/settings/data-sources',
    )
    standalone.unmount()
    render(
      <MemoryRouter>
        <ChartStatusBar {...props({ banner })} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('link', { name: 'View data sources' }).getAttribute('href')).toBe(
      '/app/settings/data-sources',
    )
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  })
})
