import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setActiveAiConversation } from '../../features/ai/active-conversation'
import { clearPreferences, loadPreferences, updatePreferences } from '../../lib/ui-preferences'
import { setFixtureModeForTests } from '../../services/saved.service'
import { mockApi, SIGNED_IN } from '../../test/mock-api'
import { renderApp } from '../../test/render-with-providers'
import { DESKTOP, MOBILE, setViewport } from '../../test/viewport'

// M10.48: on desktop the assistant's panel is docked beside the page, resizable, and not a dialog.

const API = {
  ...SIGNED_IN,
  'GET /api/v1/news': { status: 200, body: { items: [], next_cursor: null, as_of: null } },
  'GET /api/v1/news/sources': { status: 200, body: { sources: [] } },
  'GET /api/v1/meta/capabilities': { status: 200, body: { capabilities: [] } },
  'GET /api/v1/ai/status': { status: 200, body: { configured: false, model: null } },
}

beforeEach(() => {
  clearPreferences()
  setFixtureModeForTests('live')
  setViewport(DESKTOP)
})
afterEach(() => {
  setActiveAiConversation(null)
  setFixtureModeForTests('live')
})

async function openPanel() {
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Ask the research AI' }))
  const panel = await screen.findByRole('complementary', { name: 'AI Research' })
  return { user, panel }
}

describe('the docked panel on desktop', () => {
  it('opens beside the page, not over it, and is not a dialog', async () => {
    mockApi(API)
    renderApp('/app')
    const { panel } = await openPanel()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByRole('main')).toBeTruthy() // the page is still there and still usable
    expect(panel.tagName).toBe('ASIDE')
    expect(panel.getAttribute('aria-modal')).toBeNull()
    expect(panel.hasAttribute('aria-describedby')).toBe(false) // not a dialog: nothing to describe
    expect(within(panel).getByRole('heading', { name: 'AI Research', level: 2 })).toBeTruthy()
    expect(await within(panel).findByText('AI research is not connected yet.')).toBeTruthy()
  })

  it('moves focus to its title when it opens', async () => {
    mockApi(API)
    renderApp('/app')
    const { panel } = await openPanel()
    const title = within(panel).getByRole('heading', { name: 'AI Research' })
    await waitFor(() => expect(document.activeElement).toBe(title))
  })

  it('closes with the Close button and returns focus to the launcher', async () => {
    mockApi(API)
    renderApp('/app')
    const { user, panel } = await openPanel()
    await user.click(within(panel).getByRole('button', { name: 'Close' }))
    await waitFor(() =>
      expect(screen.queryByRole('complementary', { name: 'AI Research' })).toBeNull(),
    )
    await waitFor(() => expect(document.activeElement?.hasAttribute('data-ai-launcher')).toBe(true))
  })

  it('closes with Escape from inside the panel, and only from inside it', async () => {
    mockApi(API)
    renderApp('/app')
    const { user } = await openPanel()
    // Escape somewhere else on the page leaves it open
    const main = screen.getByRole('main')
    main.focus()
    await user.keyboard('{Escape}')
    expect(screen.getByRole('complementary', { name: 'AI Research' })).toBeTruthy()
    // inside it, it closes
    within(screen.getByRole('complementary', { name: 'AI Research' }))
      .getByRole('heading', { name: 'AI Research' })
      .focus()
    await user.keyboard('{Escape}')
    await waitFor(() =>
      expect(screen.queryByRole('complementary', { name: 'AI Research' })).toBeNull(),
    )
    await waitFor(() => expect(document.activeElement?.hasAttribute('data-ai-launcher')).toBe(true))
  })

  it('stays open while the user works elsewhere on the page', async () => {
    mockApi(API)
    renderApp('/app')
    const { user } = await openPanel()
    await user.click(screen.getByRole('button', { name: 'Show watchlists' }))
    await screen.findByRole('complementary', { name: 'Watchlists' })
    expect(screen.getByRole('complementary', { name: 'AI Research' })).toBeTruthy()
  })
})

describe('resizing the docked panel', () => {
  const widthOf = (panel: HTMLElement) => Number.parseInt(panel.style.width, 10)

  async function handleOf() {
    mockApi(API)
    renderApp('/app')
    const { user, panel } = await openPanel()
    const handle = within(panel).getByRole('separator', { name: 'Resize the AI panel' })
    return { user, panel, handle }
  }

  it('starts at the default width and says its range', async () => {
    const { panel, handle } = await handleOf()
    expect(widthOf(panel)).toBe(420)
    expect(handle.getAttribute('aria-orientation')).toBe('vertical')
    expect(handle.getAttribute('aria-valuenow')).toBe('420')
    expect(handle.getAttribute('aria-valuemin')).toBe('320')
    expect(handle.getAttribute('aria-valuemax')).toBe('640')
    expect(handle.tabIndex).toBe(0)
  })

  it('is widened by Left and narrowed by Right, and keeps the width', async () => {
    const { user, panel, handle } = await handleOf()
    handle.focus()
    await user.keyboard('{ArrowLeft}')
    expect(widthOf(panel)).toBe(436)
    expect(handle.getAttribute('aria-valuenow')).toBe('436')
    expect(loadPreferences().aiPanelWidth).toBe(436)
    await user.keyboard('{ArrowRight}{ArrowRight}')
    expect(widthOf(panel)).toBe(404)
    expect(loadPreferences().aiPanelWidth).toBe(404)
  })

  it('takes a bigger step with Shift', async () => {
    const { user, panel, handle } = await handleOf()
    handle.focus()
    await user.keyboard('{Shift>}{ArrowLeft}{/Shift}')
    expect(widthOf(panel)).toBe(484)
    await user.keyboard('{Shift>}{ArrowRight}{ArrowRight}{/Shift}')
    expect(widthOf(panel)).toBe(356)
  })

  it('goes to the narrowest with Home and the widest with End, and no further', async () => {
    const { user, panel, handle } = await handleOf()
    handle.focus()
    await user.keyboard('{Home}')
    expect(widthOf(panel)).toBe(320)
    await user.keyboard('{ArrowRight}')
    expect(widthOf(panel)).toBe(320) // not narrower than the narrowest
    await user.keyboard('{End}')
    expect(widthOf(panel)).toBe(640)
    await user.keyboard('{ArrowLeft}')
    expect(widthOf(panel)).toBe(640) // not wider than the widest
  })

  it('ignores keys that are not its own and does not take them from the page', async () => {
    const { user, panel, handle } = await handleOf()
    handle.focus()
    await user.keyboard('a{ArrowUp}{ArrowDown}')
    expect(widthOf(panel)).toBe(420)
  })

  it('follows a drag to the left (wider) and settles on release', async () => {
    const { panel, handle } = await handleOf()
    fireEvent.pointerDown(handle, { clientX: 1000, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: 900, pointerId: 1 })
    expect(widthOf(panel)).toBe(520)
    fireEvent.pointerMove(handle, { clientX: 1050, pointerId: 1 })
    expect(widthOf(panel)).toBe(370) // back to the right: narrower
    expect(loadPreferences().aiPanelWidth).toBe(420) // nothing is kept until the drag ends
    fireEvent.pointerUp(handle, { clientX: 1050, pointerId: 1 })
    expect(loadPreferences().aiPanelWidth).toBe(370)
  })

  it('does nothing when the pointer moves without a press', async () => {
    const { panel, handle } = await handleOf()
    fireEvent.pointerMove(handle, { clientX: 100, pointerId: 1 })
    fireEvent.pointerUp(handle, { clientX: 100, pointerId: 1 })
    expect(widthOf(panel)).toBe(420)
    expect(loadPreferences().aiPanelWidth).toBe(420)
  })

  it('cannot be dragged past either end', async () => {
    const { panel, handle } = await handleOf()
    fireEvent.pointerDown(handle, { clientX: 1000, pointerId: 1 })
    fireEvent.pointerMove(handle, { clientX: 0, pointerId: 1 })
    expect(widthOf(panel)).toBe(640)
    fireEvent.pointerMove(handle, { clientX: 5000, pointerId: 1 })
    expect(widthOf(panel)).toBe(320)
    fireEvent.pointerCancel(handle, { clientX: 5000, pointerId: 1 })
    expect(loadPreferences().aiPanelWidth).toBe(320)
  })

  it('opens at the width it was left at', async () => {
    updatePreferences({ aiPanelWidth: 500 })
    mockApi(API)
    renderApp('/app')
    const { panel } = await openPanel()
    expect(widthOf(panel)).toBe(500)
  })
})

describe('the floating launcher beside the docked panel', () => {
  it('learns the panel width, follows it as it is resized, and lets go when it closes', async () => {
    mockApi(API)
    renderApp('/app/news')
    const user = userEvent.setup()
    await screen.findByRole('heading', { name: 'News', level: 1 })
    const root = document.documentElement
    expect(root.style.getPropertyValue('--ai-panel-width')).toBe('') // nothing while it is shut
    const launcher = screen.getByRole('button', { name: 'Ask the research AI' })
    expect(launcher.getAttribute('style')).toContain('var(--ai-panel-width, 0px)')
    await user.click(launcher)
    const panel = await screen.findByRole('complementary', { name: 'AI Research' })
    expect(root.style.getPropertyValue('--ai-panel-width')).toBe('420px')
    within(panel).getByRole('separator', { name: 'Resize the AI panel' }).focus()
    await user.keyboard('{ArrowLeft}')
    expect(root.style.getPropertyValue('--ai-panel-width')).toBe('436px')
    await user.click(within(panel).getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(root.style.getPropertyValue('--ai-panel-width')).toBe(''))
  })
})

describe('on a compact screen', () => {
  beforeEach(() => setViewport(MOBILE))

  it('is still a modal sheet, not a docked panel', async () => {
    mockApi(API)
    renderApp('/app')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Ask the research AI' }))
    const dialog = await screen.findByRole('dialog', { name: 'AI Research' })
    expect(screen.queryByRole('complementary', { name: 'AI Research' })).toBeNull()
    // the status line is the dialog's description for assistive technology
    const described = dialog.getAttribute('aria-describedby')
    expect(described).toBeTruthy()
    expect(document.getElementById(described ?? '')?.textContent).toContain(
      'AI research is not connected yet.',
    )
    expect(screen.queryByRole('separator', { name: 'Resize the AI panel' })).toBeNull()
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(dialog).toBeTruthy()
  })
})
