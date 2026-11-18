import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createAppQueryClient } from '../../app/create-app'
import { ShellProvider, useShell } from '../../app/shell/shell-context'
import { clearPreferences } from '../../lib/ui-preferences'
import { setFixtureModeForTests } from '../../services/saved.service'
import { mockApi, NO_WATCHLISTS } from '../../test/mock-api'
import { DESKTOP, MOBILE, setViewport } from '../../test/viewport'
import { AiLauncher } from '../ai/ai-launcher'
import { CapabilityBadge } from '../capability/capability-badge'
import { SidebarToggle } from './header/sidebar-toggle'
import { WatchlistSidebar } from './watchlist-sidebar'

// State probe: renders what the reducer currently holds so a component's
// dispatch can be asserted without reaching into internals.
function Probe(): ReactNode {
  const { state } = useShell()
  return (
    <output data-testid="probe">
      {JSON.stringify({ sidebar: state.sidebar.open, ai: state.ai.panelOpen })}
    </output>
  )
}
const probe = () => JSON.parse(screen.getByTestId('probe').textContent ?? '{}')

function renderPart(ui: ReactNode) {
  return render(
    <QueryClientProvider client={createAppQueryClient()}>
      <MemoryRouter>
        <ShellProvider>
          {ui}
          <Probe />
        </ShellProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  clearPreferences()
  setFixtureModeForTests('live')
  mockApi(NO_WATCHLISTS)
  setViewport(DESKTOP)
})
afterEach(() => {
  vi.unstubAllGlobals()
  setFixtureModeForTests('live')
})

describe('SidebarToggle (M2.64)', () => {
  it('has an accessible name, aria-expanded and aria-controls, and dispatches the toggle', async () => {
    renderPart(<SidebarToggle />)
    const user = userEvent.setup()

    const closed = screen.getByRole('button', { name: 'Show watchlists' })
    expect(closed.getAttribute('aria-expanded')).toBe('false')
    expect(closed.getAttribute('aria-controls')).toBe('watchlist-sidebar')
    expect(probe().sidebar).toBe(false)

    await user.click(closed)
    const open = screen.getByRole('button', { name: 'Hide watchlists' })
    expect(open.getAttribute('aria-expanded')).toBe('true')
    expect(probe().sidebar).toBe(true)

    await user.keyboard('{Enter}') // keyboard-operable
    expect(probe().sidebar).toBe(false)
  })
})

describe('AiLauncher (M2.64)', () => {
  it.each([
    ['home', 'Ask the research AI'],
    ['floating', 'Ask the research AI'],
    ['sidebar', 'AI Research'],
  ] as const)(
    '%s placement: one button with an accessible name that dispatches ai/open',
    async (placement, name) => {
      renderPart(<AiLauncher placement={placement} />)
      expect(screen.getAllByRole('button')).toHaveLength(1)
      const button = screen.getByRole('button', { name })
      expect(button.hasAttribute('data-ai-launcher')).toBe(true)

      expect(probe().ai).toBe(false)
      await userEvent.setup().click(button)
      expect(probe().ai).toBe(true)
    },
  )

  it.each(['home', 'floating', 'sidebar'] as const)(
    '%s placement: on desktop it controls the docked panel and says whether it is open',
    async (placement) => {
      setViewport(DESKTOP)
      renderPart(<AiLauncher placement={placement} />)
      const button = screen.getByRole('button')
      expect(button.getAttribute('aria-controls')).toBe('ai-panel')
      expect(button.getAttribute('aria-expanded')).toBe('false')
      expect(button.hasAttribute('aria-haspopup')).toBe(false) // the panel is not a dialog there
      await userEvent.setup().click(button)
      expect(screen.getByRole('button').getAttribute('aria-expanded')).toBe('true')
    },
  )

  it.each(['home', 'floating', 'sidebar'] as const)(
    '%s placement: on a compact screen it opens a dialog and says so',
    (placement) => {
      setViewport(MOBILE)
      renderPart(<AiLauncher placement={placement} />)
      const button = screen.getByRole('button')
      expect(button.getAttribute('aria-haspopup')).toBe('dialog')
      expect(button.hasAttribute('aria-controls')).toBe(false)
      expect(button.hasAttribute('aria-expanded')).toBe(false)
    },
  )

  it('the home launcher is at least 52px and the floating one at least 48px (M2.32)', () => {
    const { unmount } = renderPart(<AiLauncher placement="home" />)
    expect(screen.getByRole('button').className).toMatch(/h-\[52px\].*w-\[52px\]/)
    unmount()
    renderPart(<AiLauncher placement="floating" />)
    expect(screen.getByRole('button').className).toMatch(/h-12 w-12/)
  })
})

describe('WatchlistSidebar (M2.64)', () => {
  it('is a labelled <aside> that hosts the footer it is given', async () => {
    renderPart(<WatchlistSidebar footer={<AiLauncher placement="sidebar" />} />)
    const aside = await screen.findByRole('complementary', {
      name: 'Watchlists',
    })
    expect(aside.tagName).toBe('ASIDE')
    expect(within(aside).getByRole('button', { name: 'AI Research' })).toBeTruthy()
  })

  it('shows a truthful empty state when nothing is saved', async () => {
    renderPart(<WatchlistSidebar footer={null} />)
    expect(await screen.findByText(/No saved instruments yet/)).toBeTruthy()
  })

  it('lists groups with identity rows that link to the instrument placeholder', async () => {
    setFixtureModeForTests('populated')
    renderPart(<WatchlistSidebar footer={null} />)
    expect(await screen.findByRole('heading', { name: 'US Market' })).toBeTruthy()
    const apple = screen.getByRole('link', { name: /AAPL/ })
    expect(apple.getAttribute('href')).toBe('/app/instrument/aapl')
    expect(screen.getByText('Very Important')).toBeTruthy()
  })

  it('wraps 80/100-character names instead of breaking the layout (M2.100)', async () => {
    setFixtureModeForTests('long')
    renderPart(<WatchlistSidebar footer={null} />)
    const group = await screen.findByRole('heading', { level: 3 })
    expect(group.textContent?.length).toBeGreaterThanOrEqual(90)
    expect(group.className).toContain('tp-wrap')
    expect(screen.getByText(/deliberately eighty characters/).className).toContain('tp-wrap')
  })
})

describe('CapabilityBadge (M2.64)', () => {
  const base = {
    id: 'x',
    display_name: 'Some Source',
    category: 'market_data' as const,
    mode: null,
    short_description: null,
    limitations: [],
  }

  it.each([
    ['available', 'Available'],
    ['configured', 'Configured'],
    ['limited', 'Limited'],
    ['blocked', 'Blocked'],
    ['offline', 'Offline'],
  ] as const)(
    'shows the source name and the status %s in words, not colour alone',
    (status, label) => {
      render(
        <ul>
          <CapabilityBadge capability={{ ...base, status }} />
        </ul>,
      )
      const item = screen.getByRole('listitem')
      expect(within(item).getByText('Some Source')).toBeTruthy()
      expect(within(item).getByText(label)).toBeTruthy()
      expect(item.querySelector('svg[aria-hidden="true"]')).not.toBeNull() // decorative icon only
      expect(item.textContent?.toLowerCase()).not.toContain('partner')
    },
  )

  it('wraps a 100-character provider name (M2.100)', () => {
    const name = 'P'.repeat(100)
    render(
      <ul>
        <CapabilityBadge capability={{ ...base, display_name: name, status: 'available' }} />
      </ul>,
    )
    expect(screen.getByText(name).className).toContain('tp-wrap')
  })
})
