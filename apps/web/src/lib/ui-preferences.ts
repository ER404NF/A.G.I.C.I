// M2.79 / M2.99: the ONE module allowed to touch browser storage. It reads
// and writes exactly one key, `tp.ui.preferences.v1`, holding only
// non-sensitive UI state (theme, density, desktop sidebar). Nothing in
// `src/` other than this file may reference web storage —
// `src/test/no-web-storage.test.ts` enforces that. The session cookie stays
// HttpOnly and unreachable from JavaScript.

export type ThemePreference = 'paper' | 'dark' | 'light' | 'system'
export type ResolvedTheme = 'paper' | 'dark' | 'light'
export type Density = 'comfortable' | 'compact'

export interface UiPreferencesV1 {
  version: 1
  theme: ThemePreference
  density: Density
  desktopSidebarOpen: boolean
  // M10.48: the docked AI panel's width in CSS pixels (desktop only)
  aiPanelWidth: number
}

export const AI_PANEL_WIDTH = { min: 320, max: 640, default: 420 } as const

export function clampAiPanelWidth(width: number): number {
  return Math.min(AI_PANEL_WIDTH.max, Math.max(AI_PANEL_WIDTH.min, Math.round(width)))
}

export const UI_PREFERENCES_KEY = 'tp.ui.preferences.v1'

// Paper (ink black, paper white, neon orange) is the default look; dark and light stay available.
// The desktop sidebar starts closed.
export const DEFAULT_PREFERENCES: UiPreferencesV1 = {
  version: 1,
  theme: 'paper',
  density: 'comfortable',
  desktopSidebarOpen: false,
  aiPanelWidth: AI_PANEL_WIDTH.default,
}

const THEMES: readonly ThemePreference[] = ['paper', 'dark', 'light', 'system']
const DENSITIES: readonly Density[] = ['comfortable', 'compact']

// Validates untrusted parsed JSON field by field; anything wrong falls back
// to the default for that field (a corrupt blob never breaks startup).
export function parsePreferences(raw: unknown): UiPreferencesV1 {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    return { ...DEFAULT_PREFERENCES }
  }
  const candidate = raw as Record<string, unknown>
  if (candidate.version !== 1) return { ...DEFAULT_PREFERENCES }
  return {
    version: 1,
    theme: THEMES.includes(candidate.theme as ThemePreference)
      ? (candidate.theme as ThemePreference)
      : DEFAULT_PREFERENCES.theme,
    density: DENSITIES.includes(candidate.density as Density)
      ? (candidate.density as Density)
      : DEFAULT_PREFERENCES.density,
    desktopSidebarOpen:
      typeof candidate.desktopSidebarOpen === 'boolean'
        ? candidate.desktopSidebarOpen
        : DEFAULT_PREFERENCES.desktopSidebarOpen,
    // a width outside the range (or not a number) is the default, never a broken layout
    aiPanelWidth:
      typeof candidate.aiPanelWidth === 'number' && Number.isFinite(candidate.aiPanelWidth)
        ? clampAiPanelWidth(candidate.aiPanelWidth)
        : DEFAULT_PREFERENCES.aiPanelWidth,
  }
}

// Storage access can throw (private mode, blocked site data) — every call
// is guarded and the app works without persistence.
function storage(): Storage | null {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

export function loadPreferences(): UiPreferencesV1 {
  try {
    const raw = storage()?.getItem(UI_PREFERENCES_KEY)
    if (!raw) return { ...DEFAULT_PREFERENCES }
    return parsePreferences(JSON.parse(raw))
  } catch {
    return { ...DEFAULT_PREFERENCES }
  }
}

export function savePreferences(preferences: UiPreferencesV1): void {
  try {
    storage()?.setItem(UI_PREFERENCES_KEY, JSON.stringify(preferences))
  } catch {
    // Persistence is a convenience; failing to save must never break the UI.
  }
}

export function updatePreferences(
  patch: Partial<Omit<UiPreferencesV1, 'version'>>,
): UiPreferencesV1 {
  const next = parsePreferences({ ...loadPreferences(), ...patch })
  savePreferences(next)
  return next
}

// M2.5 steps 3-5: resolve `system`, then set the root `data-theme` and the
// CSS `color-scheme` (the latter follows `data-theme` in themes.css).
export function resolveTheme(preference: ThemePreference): ResolvedTheme {
  if (preference !== 'system') return preference
  try {
    return window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'
  } catch {
    return 'dark'
  }
}

export function applyTheme(
  preference: ThemePreference,
  root: HTMLElement = document.documentElement,
): void {
  root.setAttribute('data-theme', resolveTheme(preference))
}

export function applyDensity(density: Density, root: HTMLElement = document.documentElement): void {
  root.setAttribute('data-density', density)
}

// Removes the stored preferences (used by tests and a future "reset UI" action).
export function clearPreferences(): void {
  try {
    storage()?.removeItem(UI_PREFERENCES_KEY)
  } catch {
    // nothing to clear / storage unavailable
  }
}

// M5.79: chart preferences live in this same audited module under their own key. The module still
// owns ALL web-storage access; callers (features/chart/state/chart-preferences.ts) validate the
// shape, this only moves an untrusted JSON value in and out. No market values are ever stored.
export const CHART_PREFERENCES_KEY = 'tp.chart.preferences.v1'

export function loadChartPreferencesRaw(): unknown {
  try {
    const raw = storage()?.getItem(CHART_PREFERENCES_KEY)
    return raw ? (JSON.parse(raw) as unknown) : null
  } catch {
    return null
  }
}

export function saveChartPreferencesRaw(value: unknown): void {
  try {
    storage()?.setItem(CHART_PREFERENCES_KEY, JSON.stringify(value))
  } catch {
    // a convenience only; never breaks the UI
  }
}

export function clearChartPreferences(): void {
  try {
    storage()?.removeItem(CHART_PREFERENCES_KEY)
  } catch {
    // nothing to clear / storage unavailable
  }
}
