import type { JSX } from 'react'
import { useShell } from '../../app/shell/shell-context'
import { selectAiPlacement } from '../../app/shell/shell-selectors'
import { AiLauncher } from '../../components/ai/ai-launcher'
import { Button } from '../../components/ui/button'
import type { SavedGroupSummary } from '../../services/saved.service'
import { HOME_MAX_GROUPS } from './home.fixtures'
import { SavedGroupPreview } from './saved-group-preview'

// M2.22: "Your workspace" with a compact saved overview (max 3 groups),
// while global search stays in the header. "Open Watchlists" opens the
// sidebar (M2.96 "View all").
export function PopulatedHome({ groups }: { groups: SavedGroupSummary[] }): JSX.Element {
  const { state, dispatch } = useShell()
  const launcherHere = selectAiPlacement('home', state.sidebar.open) === 'home'
  const shown = groups.slice(0, HOME_MAX_GROUPS)

  return (
    <div className="mx-auto flex max-w-[960px] flex-col gap-6 px-4 py-8">
      <h1 className="text-2xl font-semibold text-tp-text">Your workspace</h1>

      <div className="grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(min(100%,18rem),1fr))]">
        {shown.map((group) => (
          <SavedGroupPreview key={group.id} group={group} />
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-4">
        {!state.sidebar.open && (
          <Button onClick={() => dispatch({ type: 'sidebar/open' })}>Open Watchlists</Button>
        )}
        {launcherHere && (
          <div className="flex items-center gap-3">
            <AiLauncher placement="home" />
            <span className="text-sm text-tp-text-2">Ask the research AI</span>
          </div>
        )}
      </div>
    </div>
  )
}
