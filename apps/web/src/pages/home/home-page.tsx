import type { JSX } from 'react'
import { Skeleton } from '../../components/ui/skeleton'
import { usePageTitle } from '../../hooks/use-page-title'
import { useHomeSavedState } from '../../services/saved.service'
import { EmptyHome } from './empty-home'
import { PopulatedHome } from './populated-home'
import { SetupBanner } from './setup-banner'

// M2.20: Home renders one of three saved states. The <main> landmark and the
// header/sidebar are supplied by the shell (M2.15); the page owns the <h1>.
export function HomePage(): JSX.Element {
  usePageTitle('Workspace')
  const saved = useHomeSavedState()

  if (saved.kind === 'loading') {
    // Fixed-size placeholders: the layout does not jump when content arrives (M2.56).
    return (
      <div aria-busy="true" className="mx-auto flex max-w-[960px] flex-col gap-4 px-4 py-10">
        <h1 className="sr-only">Workspace</h1>
        <Skeleton className="mx-auto h-[52px] w-full max-w-[720px]" />
        <Skeleton className="mx-auto h-14 w-14 rounded-full" />
      </div>
    )
  }
  // A watchlist failure never blocks Home (M2.54): fall back to the search-first page.
  return (
    <>
      {saved.kind === 'empty' || saved.kind === 'error' ? (
        <EmptyHome />
      ) : (
        <PopulatedHome groups={saved.groups} />
      )}
      <SetupBanner />
    </>
  )
}
