import type { JSX } from 'react'
import { Link } from 'react-router'
import { usePageTitle } from '../../hooks/use-page-title'
import { ROUTES } from '../../router/routes'

// M2.36: Settings index. Only the two sections M2 owns; broker credentials,
// risk limits, AI keys and exchange licences are explicitly NOT here.
export function SettingsIndex(): JSX.Element {
  usePageTitle('Settings')
  return (
    <section aria-labelledby="settings-heading">
      <h1 id="settings-heading" className="text-2xl font-semibold text-tp-text">
        Settings
      </h1>
      <ul className="mt-4 grid gap-3">
        <li>
          <Link
            to={ROUTES.settingsAppearance}
            className="block rounded-tp-lg border border-tp-line bg-tp-panel p-4 hover:bg-tp-surface"
          >
            <span className="font-semibold text-tp-text">Appearance</span>
            <span className="block text-sm text-tp-text-2">Theme and density</span>
          </Link>
        </li>
        <li>
          <Link
            to={ROUTES.settingsDataSources}
            className="block rounded-tp-lg border border-tp-line bg-tp-panel p-4 hover:bg-tp-surface"
          >
            <span className="font-semibold text-tp-text">Data sources</span>
            <span className="block text-sm text-tp-text-2">
              Which data and model sources are available (read-only)
            </span>
          </Link>
        </li>
      </ul>
    </section>
  )
}
