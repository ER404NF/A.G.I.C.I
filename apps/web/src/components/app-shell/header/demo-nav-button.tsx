import { Wallet } from 'lucide-react'
import type { JSX } from 'react'
import { NavLink } from 'react-router'
import { ROUTES } from '../../../router/routes'

// ADR-0101: demo (paper) trading, next to News.
export function DemoNavButton(): JSX.Element {
  return (
    <NavLink
      to={ROUTES.demo}
      aria-label="Wallets"
      className={({ isActive }) =>
        `tp-target inline-flex shrink-0 items-center justify-center gap-2 rounded-tp-md px-3 font-semibold ${
          isActive ? 'bg-tp-surface text-tp-text' : 'text-tp-text-2 hover:bg-tp-surface'
        }`
      }
    >
      <Wallet aria-hidden="true" className="h-5 w-5" />
      <span aria-hidden="true" className="hidden md:inline">
        Wallets
      </span>
    </NavLink>
  )
}
