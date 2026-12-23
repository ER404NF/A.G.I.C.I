import type { JSX } from 'react'
import { useShell } from '../../app/shell/shell-context'
import { selectAiPlacement } from '../../app/shell/shell-selectors'
import { AiLauncher } from '../../components/ai/ai-launcher'
import { SearchField } from '../../components/app-shell/header/search-field'
import { CapabilityStrip } from '../../components/capability/capability-strip'

// M2.21: search is dominant, the AI launcher secondary, the provider strip
// tertiary. No invented movers, prices, news, predictions or advertising.
export function EmptyHome(): JSX.Element {
  const { state } = useShell()
  // The launcher lives here only while the sidebar is closed (M2.31).
  const launcherHere = selectAiPlacement('home', state.sidebar.open) === 'home'

  return (
    <div className="mx-auto flex min-h-full max-w-[960px] flex-col items-center justify-center gap-10 px-4 py-10">
      <section aria-labelledby="home-search-heading" className="w-full text-center">
        <h1
          id="home-search-heading"
          className="mx-auto mb-6 text-2xl font-semibold text-tp-text sm:text-[32px] sm:leading-tight"
        >
          Search markets
        </h1>
        {/* M2.76: desktop max-width ~720px, 52px tall; on mobile the full page
            width with >= 48px height. */}
        <div className="mx-auto w-full max-w-[720px]">
          <SearchField id="home-search" size="hero" />
        </div>
      </section>

      {launcherHere && (
        <div className="flex flex-col items-center gap-2">
          <AiLauncher placement="home" />
          <span className="text-sm text-tp-text-2">Ask the research AI</span>
        </div>
      )}

      <CapabilityStrip />
    </div>
  )
}
