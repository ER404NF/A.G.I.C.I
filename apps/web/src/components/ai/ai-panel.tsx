import { X } from 'lucide-react'
import type { JSX } from 'react'
import { Dialog } from 'radix-ui'
import { useShell } from '../../app/shell/shell-context'
import { selectAiPanelOpen } from '../../app/shell/shell-selectors'
import { Z } from '../../lib/z-index'
import { useAiConfigured } from '../../services/ai.service'
import { AiPanelBody } from './ai-panel-body'

// M10.48: on compact screens the assistant's panel is a full-height modal sheet. On desktop it is
// docked beside the page instead (ai-dock.tsx); both show the same body.

export function AiPanel(): JSX.Element {
  const { state, dispatch } = useShell()
  const open = selectAiPanelOpen(state)
  const configured = useAiConfigured()

  return (
    <Dialog.Root
      open={open}
      onOpenChange={(next) => dispatch({ type: next ? 'ai/open' : 'ai/close' })}
    >
      <Dialog.Portal>
        <Dialog.Overlay style={{ zIndex: Z.modalScrim }} className="fixed inset-0 bg-tp-scrim" />
        <Dialog.Content
          style={{ zIndex: Z.modal }}
          // Return focus to whichever launcher exists NOW (it may have moved
          // between the home page, the floating spot and the sidebar footer).
          onCloseAutoFocus={(event) => {
            const launcher = document.querySelector<HTMLElement>('[data-ai-launcher]')
            if (launcher) {
              event.preventDefault()
              launcher.focus()
            }
          }}
          className={
            configured
              ? 'fixed inset-x-0 bottom-0 top-8 mx-auto flex w-full max-w-2xl flex-col rounded-t-tp-lg border border-tp-line bg-tp-elevated p-4 shadow-2xl sm:inset-y-8 sm:rounded-tp-lg'
              : 'fixed left-1/2 top-1/2 w-[calc(100%-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 rounded-tp-lg border border-tp-line bg-tp-elevated p-6 shadow-2xl'
          }
        >
          <div className="flex items-start justify-between gap-4">
            <Dialog.Title className="text-xl font-semibold text-tp-text">AI Research</Dialog.Title>
            <Dialog.Close
              aria-label="Close"
              className="tp-target inline-flex items-center justify-center rounded-tp-md text-tp-text-2 hover:bg-tp-surface"
            >
              <X aria-hidden="true" className="h-5 w-5" />
            </Dialog.Close>
          </div>
          <AiPanelBody />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
