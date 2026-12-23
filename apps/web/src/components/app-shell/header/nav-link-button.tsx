import type { LucideIcon } from 'lucide-react'
import type { JSX } from 'react'
import { NavLink } from 'react-router'

// One primary navigation link: an icon, a label that hides on small screens (the accessible
// name stays), and the active state. The header's other links share this look.
export function NavLinkButton({
  to,
  label,
  icon: Icon,
}: {
  to: string
  label: string
  icon: LucideIcon
}): JSX.Element {
  return (
    <NavLink
      to={to}
      aria-label={label}
      className={({ isActive }) =>
        `tp-target inline-flex shrink-0 items-center justify-center gap-2 rounded-tp-md px-3 font-semibold ${
          isActive ? 'bg-tp-surface text-tp-text' : 'text-tp-text-2 hover:bg-tp-surface'
        }`
      }
    >
      <Icon aria-hidden="true" className="h-5 w-5" />
      <span aria-hidden="true" className="hidden lg:inline">
        {label}
      </span>
    </NavLink>
  )
}
