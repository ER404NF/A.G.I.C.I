import type { JSX } from 'react'
import { useToast } from '../../components/ui/toast'
import { usePageTitle } from '../../hooks/use-page-title'
import { useTheme } from '../../hooks/use-theme'
import type { Density, ThemePreference } from '../../lib/ui-preferences'

const THEMES: { value: ThemePreference; label: string }[] = [
  { value: 'paper', label: 'Paper' },
  { value: 'dark', label: 'Dark' },
  { value: 'light', label: 'Light' },
  { value: 'system', label: 'System' },
]
const DENSITIES: { value: Density; label: string }[] = [
  { value: 'comfortable', label: 'Comfortable' },
  { value: 'compact', label: 'Compact' },
]

// M2.36: native radio groups (real fieldset/legend semantics, arrow-key
// navigation for free). The choice applies immediately and is stored as
// non-sensitive UI state only.
export function AppearanceSettings(): JSX.Element {
  usePageTitle('Appearance')
  const { theme, density, setTheme, setDensity } = useTheme()
  const { notify } = useToast()

  return (
    <section aria-labelledby="appearance-heading" className="flex flex-col gap-6">
      <h1 id="appearance-heading" className="text-2xl font-semibold text-tp-text">
        Appearance
      </h1>

      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1 text-base font-semibold text-tp-text">Theme</legend>
        {THEMES.map((option) => (
          <label key={option.value} className="tp-target flex items-center gap-3 text-tp-text">
            <input
              type="radio"
              name="theme"
              value={option.value}
              checked={theme === option.value}
              onChange={() => {
                setTheme(option.value)
                notify('Theme saved')
              }}
              className="h-4 w-4 accent-[var(--color-accent)]"
            />
            {option.label}
          </label>
        ))}
      </fieldset>

      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1 text-base font-semibold text-tp-text">Density</legend>
        {DENSITIES.map((option) => (
          <label key={option.value} className="tp-target flex items-center gap-3 text-tp-text">
            <input
              type="radio"
              name="density"
              value={option.value}
              checked={density === option.value}
              onChange={() => {
                setDensity(option.value)
                notify('Density saved')
              }}
              className="h-4 w-4 accent-[var(--color-accent)]"
            />
            {option.label}
          </label>
        ))}
      </fieldset>
    </section>
  )
}
