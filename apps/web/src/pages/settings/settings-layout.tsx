import type { JSX } from 'react'
import { NavLink, Outlet } from 'react-router'
import { ROUTES } from '../../router/routes'

const LINK = 'tp-target flex items-center rounded-tp-md px-3 font-semibold hover:bg-tp-surface'

// M2.36 / M2.71: settings sections are ordinary URL navigation — links in
// <nav aria-label="Settings">, with aria-current on the active one. NOT ARIA
// tabs (tabs are for in-page panels, not routes).
export function SettingsLayout(): JSX.Element {
  return (
    <div className="mx-auto grid max-w-[960px] gap-6 px-4 py-6 md:grid-cols-[14rem_minmax(0,1fr)]">
      <nav
        aria-label="Settings"
        className="flex flex-row flex-wrap content-start gap-1 md:flex-col md:flex-nowrap"
      >
        {[
          { to: ROUTES.settings, label: 'Overview', end: true },
          { to: ROUTES.settingsSetup, label: 'Setup check', end: false },
          { to: ROUTES.settingsAppearance, label: 'Appearance', end: false },
          { to: ROUTES.settingsDataSources, label: 'Data sources', end: false },
          { to: ROUTES.settingsAbout, label: 'About', end: false },
        ].map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={({ isActive }) =>
              `${LINK} ${isActive ? 'bg-tp-surface text-tp-text' : 'text-tp-text-2'}`
            }
          >
            {item.label}
          </NavLink>
        ))}
      </nav>
      <div className="min-w-0">
        <Outlet />
      </div>
    </div>
  )
}
