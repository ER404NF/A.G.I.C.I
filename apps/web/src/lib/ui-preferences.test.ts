import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  applyDensity,
  AI_PANEL_WIDTH,
  applyTheme,
  clampAiPanelWidth,
  DEFAULT_PREFERENCES,
  loadPreferences,
  parsePreferences,
  resolveTheme,
  savePreferences,
  UI_PREFERENCES_KEY,
  updatePreferences,
} from './ui-preferences'

beforeEach(() => {
  window.localStorage.clear()
  // jsdom does not implement matchMedia; give the tests something to spy on.
  if (typeof window.matchMedia !== 'function') {
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      writable: true,
      value: () => ({ matches: false }),
    })
  }
})
afterEach(() => vi.restoreAllMocks())

describe('parsePreferences', () => {
  it('defaults to paper / comfortable / sidebar closed', () => {
    expect(DEFAULT_PREFERENCES).toEqual({
      version: 1,
      theme: 'paper',
      density: 'comfortable',
      desktopSidebarOpen: false,
      aiPanelWidth: 420,
    })
  })

  it('accepts the paper theme', () => {
    expect(parsePreferences({ version: 1, theme: 'paper' }).theme).toBe('paper')
  })

  it('accepts a valid blob', () => {
    const valid = {
      version: 1,
      theme: 'light',
      density: 'compact',
      desktopSidebarOpen: true,
      aiPanelWidth: 500,
    }
    expect(parsePreferences(valid)).toEqual(valid)
  })

  it.each([null, undefined, 5, 'x', [], { version: 2 }, {}])('falls back for %j', (raw) => {
    expect(parsePreferences(raw)).toEqual(DEFAULT_PREFERENCES)
  })

  it('repairs individual bad fields without discarding good ones', () => {
    expect(
      parsePreferences({
        version: 1,
        theme: 'neon',
        density: 'compact',
        desktopSidebarOpen: 'yes',
      }),
    ).toEqual({
      version: 1,
      theme: 'paper',
      density: 'compact',
      desktopSidebarOpen: false,
      aiPanelWidth: 420,
    })
  })

  it('drops unknown fields (nothing but the known ones is ever kept)', () => {
    const parsed = parsePreferences({
      ...DEFAULT_PREFERENCES,
      token: 'secret',
      extra: 1,
    })
    expect(Object.keys(parsed).sort()).toEqual([
      'aiPanelWidth',
      'density',
      'desktopSidebarOpen',
      'theme',
      'version',
    ])
  })
})

describe('load / save / update', () => {
  it('round-trips through the single allowed key', () => {
    savePreferences({
      version: 1,
      theme: 'system',
      density: 'compact',
      desktopSidebarOpen: true,
      aiPanelWidth: 420,
    })
    expect(Object.keys(window.localStorage)).toEqual([UI_PREFERENCES_KEY])
    expect(loadPreferences().theme).toBe('system')
  })

  it('survives corrupt JSON', () => {
    window.localStorage.setItem(UI_PREFERENCES_KEY, '{not json')
    expect(loadPreferences()).toEqual(DEFAULT_PREFERENCES)
  })

  it('merges a patch over the stored value', () => {
    savePreferences({ ...DEFAULT_PREFERENCES, theme: 'light' })
    expect(updatePreferences({ density: 'compact' })).toEqual({
      version: 1,
      theme: 'light',
      density: 'compact',
      desktopSidebarOpen: false,
      aiPanelWidth: 420,
    })
  })

  it('never throws when storage is unavailable', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('quota')
    })
    expect(loadPreferences()).toEqual(DEFAULT_PREFERENCES)
    expect(() => savePreferences(DEFAULT_PREFERENCES)).not.toThrow()
  })

  it('never throws when the storage accessor itself throws', () => {
    vi.spyOn(window, 'localStorage', 'get').mockImplementation(() => {
      throw new Error('denied')
    })
    expect(loadPreferences()).toEqual(DEFAULT_PREFERENCES)
    expect(() => savePreferences(DEFAULT_PREFERENCES)).not.toThrow()
  })
})

describe('theme application', () => {
  it('resolves explicit themes as-is and `system` from the media query', () => {
    expect(resolveTheme('dark')).toBe('dark')
    expect(resolveTheme('light')).toBe('light')
    vi.spyOn(window, 'matchMedia').mockReturnValue({
      matches: true,
    } as MediaQueryList)
    expect(resolveTheme('system')).toBe('light')
    vi.spyOn(window, 'matchMedia').mockReturnValue({
      matches: false,
    } as MediaQueryList)
    expect(resolveTheme('system')).toBe('dark')
  })

  it('falls back to dark when matchMedia is unavailable', () => {
    vi.spyOn(window, 'matchMedia').mockImplementation(() => {
      throw new Error('no matchMedia')
    })
    expect(resolveTheme('system')).toBe('dark')
  })

  it('sets data-theme and data-density on the root', () => {
    const root = document.createElement('div')
    applyTheme('light', root)
    applyDensity('compact', root)
    expect(root.getAttribute('data-theme')).toBe('light')
    expect(root.getAttribute('data-density')).toBe('compact')
  })
})

describe('the docked AI panel width (M10.48)', () => {
  it('is kept inside its range, rounded to whole pixels', () => {
    expect(AI_PANEL_WIDTH).toEqual({ min: 320, max: 640, default: 420 })
    expect(clampAiPanelWidth(100)).toBe(320)
    expect(clampAiPanelWidth(320)).toBe(320)
    expect(clampAiPanelWidth(500.4)).toBe(500)
    expect(clampAiPanelWidth(640)).toBe(640)
    expect(clampAiPanelWidth(9999)).toBe(640)
  })

  it('is read from storage as a number in range, and repaired otherwise', () => {
    expect(parsePreferences({ version: 1, aiPanelWidth: 555 }).aiPanelWidth).toBe(555)
    expect(parsePreferences({ version: 1, aiPanelWidth: 100 }).aiPanelWidth).toBe(320)
    expect(parsePreferences({ version: 1, aiPanelWidth: 5000 }).aiPanelWidth).toBe(640)
    for (const bad of ['wide', null, NaN, Infinity, {}, [500]]) {
      expect(parsePreferences({ version: 1, aiPanelWidth: bad }).aiPanelWidth).toBe(420)
    }
  })

  it('is absent from a blob saved before it existed, and then is the default', () => {
    window.localStorage.setItem(
      UI_PREFERENCES_KEY,
      JSON.stringify({ version: 1, theme: 'light', density: 'compact', desktopSidebarOpen: true }),
    )
    expect(loadPreferences()).toEqual({
      version: 1,
      theme: 'light',
      density: 'compact',
      desktopSidebarOpen: true,
      aiPanelWidth: 420,
    })
  })

  it('is saved by an update without touching the rest', () => {
    savePreferences({ ...DEFAULT_PREFERENCES, theme: 'light' })
    expect(updatePreferences({ aiPanelWidth: 480 })).toEqual({
      ...DEFAULT_PREFERENCES,
      theme: 'light',
      aiPanelWidth: 480,
    })
    expect(loadPreferences().aiPanelWidth).toBe(480)
  })
})
