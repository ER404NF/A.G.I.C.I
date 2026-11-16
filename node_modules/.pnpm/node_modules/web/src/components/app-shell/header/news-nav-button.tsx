import { Newspaper } from 'lucide-react'
import type { JSX } from 'react'
import { NavLink } from 'react-router'
import { ROUTES } from '../../../router/routes'

// M2.34: News is a normal navigation link to /app/news (Back/Forward behave
// naturally). Text label collapses on small screens; the accessible name stays.
export function NewsNavButton(): JSX.Element {
  return (
    <NavLink
      to={ROUTES.news}
      aria-label="News"
      className={({ isActive }) =>
        `tp-target inline-flex shrink-0 items-center justify-center gap-2 rounded-tp-md px-3 font-semibold ${
          isActive ? 'bg-tp-surface text-tp-text' : 'text-tp-text-2 hover:bg-tp-surface'
        }`
      }
    >
      <Newspaper aria-hidden="true" className="h-5 w-5" />
      <span aria-hidden="true" className="hidden md:inline">
        News
      </span>
    </NavLink>
  )
}
