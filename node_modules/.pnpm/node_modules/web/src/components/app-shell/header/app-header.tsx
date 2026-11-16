import type { JSX } from 'react'
import { Z } from '../../../lib/z-index'
import { HeaderSearch } from './header-search'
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
      className="sticky top-0 flex h-[var(--header-height-mobile)] shrink-0 items-center gap-2 border-b border-tp-line bg-tp-panel px-3 sm:h-[var(--header-height)] sm:gap-3 sm:px-4"
    >
      <ProductMark />
      <HeaderSearch />
      <nav aria-label="Primary" className="flex shrink-0 items-center gap-1">
        <NewsNavButton />
        <SidebarToggle />
      </nav>
      <ProfileMenu />
    </header>
  )
}
