import { X } from 'lucide-react'
import type { JSX, ReactNode } from 'react'
import { Dialog } from 'radix-ui'
import { Z } from '../../lib/z-index'
import { WatchlistPanel } from './watchlist-panel'

// Compact/mobile sidebar (M2.29): a modal Radix Dialog drawer with a visible
// "Watchlists" title, contained focus, Escape to close, a visible close
// button, and focus returned to the header trigger.
export interface MobileWatchlistDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  footer: ReactNode
}

export function MobileWatchlistDialog({
  open,
  onOpenChange,
  footer,
}: MobileWatchlistDialogProps): JSX.Element {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay style={{ zIndex: Z.modalScrim }} className="fixed inset-0 bg-tp-scrim" />
        <Dialog.Content
          id="watchlist-sidebar"
          style={{ zIndex: Z.modal }}
          aria-describedby={undefined}
          onCloseAutoFocus={(event) => {
            // The AI launcher may have taken over the close (M2.69: AI closes the
            // drawer first); otherwise return focus to the header trigger.
            const target = document.querySelector<HTMLElement>('[data-sidebar-toggle]')
            if (target) {
              event.preventDefault()
              target.focus()
            }
          }}
          className="fixed bottom-0 right-0 top-0 flex w-[min(24rem,100%)] flex-col border-l border-tp-line bg-tp-panel shadow-2xl"
        >
          <Dialog.Title className="sr-only">Watchlists</Dialog.Title>
          <Dialog.Close
            aria-label="Close watchlists"
            className="tp-target absolute right-2 top-2 inline-flex items-center justify-center rounded-tp-md text-tp-text-2 hover:bg-tp-surface"
          >
            <X aria-hidden="true" className="h-5 w-5" />
          </Dialog.Close>
          <WatchlistPanel footer={footer} />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
