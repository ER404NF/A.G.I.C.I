import { useCallback, useEffect, useState } from 'react'
import {
  applyDensity,
  applyTheme,
  loadPreferences,
  updatePreferences,
  type Density,
  type ThemePreference,
} from '../lib/ui-preferences'

// M2.5 / M2.36: theme + density preferences. Changes apply to <html> at once
// and persist (non-sensitive UI state only). `system` follows the OS setting
// live via prefers-color-scheme.
export function useTheme() {
  const [theme, setThemeState] = useState<ThemePreference>(() => loadPreferences().theme)
  const [density, setDensityState] = useState<Density>(() => loadPreferences().density)

  const setTheme = useCallback((next: ThemePreference) => {
    updatePreferences({ theme: next })
    applyTheme(next)
    setThemeState(next)
  }, [])

  const setDensity = useCallback((next: Density) => {
    updatePreferences({ density: next })
    applyDensity(next)
    setDensityState(next)
  }, [])

  useEffect(() => {
    if (theme !== 'system' || typeof window.matchMedia !== 'function') return
    const list = window.matchMedia('(prefers-color-scheme: light)')
    const onChange = () => applyTheme('system')
    list.addEventListener('change', onChange)
    return () => list.removeEventListener('change', onChange)
  }, [theme])

  return { theme, density, setTheme, setDensity }
}
