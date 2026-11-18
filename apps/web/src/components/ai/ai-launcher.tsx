import { Bot } from 'lucide-react'
import type { JSX } from 'react'
import { useShell } from '../../app/shell/shell-context'
import { selectAiPanelOpen } from '../../app/shell/shell-selectors'
import type { AiPlacement } from '../../app/shell/shell.types'
import { Z } from '../../lib/z-index'
import { AI_PANEL_ID, AI_PANEL_WIDTH_VAR } from './ai-dock'

// M2.31 / M2.32: exactly ONE AiLauncher is ever rendered (never two with one
// hidden by CSS). Where it appears is chosen by `selectAiPlacement`; the
// panel's open/closed state lives in the shell reducer, so relocating the
// button never resets it. `data-ai-launcher` lets the AI panel return focus
// to whichever instance currently exists. On desktop the panel is docked beside the
// page, so the button says what it controls and whether it is open; on compact
// screens the panel is a dialog, and the button says so.
export function AiLauncher({ placement }: { placement: AiPlacement }): JSX.Element {
  const { state, dispatch } = useShell()
  const open = () => dispatch({ type: 'ai/open' })
  const panel =
    state.sidebar.mode === 'docked'
      ? { 'aria-controls': AI_PANEL_ID, 'aria-expanded': selectAiPanelOpen(state) }
      : { 'aria-haspopup': 'dialog' as const }

  if (placement === 'sidebar') {
    return (
      <button
        type="button"
        data-ai-launcher=""
        {...panel}
        onClick={open}
        className="tp-target flex w-full items-center gap-2 rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 font-semibold text-tp-text hover:bg-tp-elevated"
      >
        <Bot aria-hidden="true" className="h-5 w-5" />
        AI Research
      </button>
    )
  }

  if (placement === 'floating') {
    return (
      <button
        type="button"
        data-ai-launcher=""
        {...panel}
        aria-label="Ask the research AI"
        onClick={open}
        style={{
          zIndex: Z.dockedPanel,
          // beside the docked panel when it is open, not over it (the width is 0 when it is not)
          right: `calc(max(1rem, env(safe-area-inset-right)) + min(var(${AI_PANEL_WIDTH_VAR}, 0px), 50vw))`,
          bottom: 'max(1rem, env(safe-area-inset-bottom))',
        }}
        className="fixed inline-flex h-12 w-12 items-center justify-center rounded-full bg-tp-accent text-tp-on-accent shadow-lg transition-colors hover:bg-tp-accent-hover"
      >
        <Bot aria-hidden="true" className="h-6 w-6" />
      </button>
    )
  }

  // home: circular 56px desktop / 52px mobile, with nearby text supplied by the page.
  return (
    <button
      type="button"
      data-ai-launcher=""
      {...panel}
      aria-label="Ask the research AI"
      onClick={open}
      className="inline-flex h-[52px] w-[52px] items-center justify-center rounded-full bg-tp-accent text-tp-on-accent shadow-lg transition-colors hover:bg-tp-accent-hover sm:h-14 sm:w-14"
    >
      <Bot aria-hidden="true" className="h-6 w-6" />
    </button>
  )
}
