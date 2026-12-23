import type { JSX } from 'react'
import { Z } from '../../../lib/z-index'
import { HeaderSearch } from './header-search'
import { DemoNavButton } from './demo-nav-button'
import { Bot, MapPinned, Settings, Users } from 'lucide-react'
import { ROUTES } from '../../../router/routes'
import { NavLinkButton } from './nav-link-button'
import { NewsNavButton } from './news-nav-button'
import { ProductMark } from './product-mark'
import { ProfileMenu } from './profile-menu'
import { SidebarToggle } from './sidebar-toggle'

// M2.16 exact order: [Product] [Search.......] [News] [Watchlists] [Profile].
// 56px tall (52px on mobile), sticky, below every modal layer (Z scale).
// Primary links live in <nav aria-label="Primary">.
export function AppHeader(): JSX.Element {
  return (
    <header
      style={{ zIndex: Z.stickyHeader }}
      className="sticky top-0 flex h-[var(--header-height-mobile)] shrink-0 items-center border-b border-tp-line bg-tp-panel px-1 sm:h-[var(--header-height)] sm:gap-3 sm:px-4"
    >
      <ProductMark />
      <HeaderSearch />
      <nav
        aria-label="Primary"
        className="flex min-w-0 items-center overflow-x-auto sm:shrink-0 sm:gap-1 sm:overflow-visible"
      >
        <DemoNavButton />
        <NavLinkButton to={ROUTES.traders} label="AI traders" icon={Users} />
        <NewsNavButton />
        <NavLinkButton to={ROUTES.exposure} label="Exposure" icon={MapPinned} />
        <NavLinkButton to={ROUTES.agent} label="Agent" icon={Bot} />
        <NavLinkButton to={ROUTES.settingsSetup} label="Setup" icon={Settings} />
        <SidebarToggle />
      </nav>
      <ProfileMenu />
    </header>
  )
}
